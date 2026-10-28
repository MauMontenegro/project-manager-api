"""Señales para el asistente de IA: lo que pide atención en los proyectos que la persona puede ver.

Se calculan con reglas explícitas (vencimientos, bloqueos, semáforos de plazo y costo, fin proyectado, riesgos,
decisiones pendientes, estatus y horas, carga, desfase) para que el modelo no invente datos: solo las explica, las
prioriza y propone qué hacer, citando el proyecto o la tarea.
"""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Actor
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.control import RegistroHoras, ReporteEstatus, Riesgo, SolicitudCambio
from app.models.enums import EstadoCambio, EstadoHito, EstadoRiesgo, EstadoTarea, RolSistema, Semaforo, TipoRecurso
from app.models.operacion import HitoEntregable, Tarea
from app.models.organizacion import Usuario
from app.models.proyecto import Proyecto
from app.schemas.asistente import Senal, SenalesAsistente
from app.services import bloqueo_service, calendario, capacidad_service, usuario_service, visibilidad

DIAS_BLOQUEO_ALTO = 3   # bloqueo abierto por más de 3 días hábiles: severidad alta
DESFASE_ALTO = 5        # 5+ días hábiles de atraso contra el plan original
FIN_TARDE_ALTO = 10     # fin proyectado más de 10 días hábiles después de lo comprometido
SEVERIDAD_RIESGO_ALTA = 15
MAX_POR_TIPO = 15


def _alcance(actor: Actor) -> str:
    if actor.es_admin:
        return "Todos los proyectos y personas"
    if actor.rol in (RolSistema.GERENTE, RolSistema.LIDER) and actor.departamento:
        return f"Proyectos y personas de {actor.departamento.value}, y los proyectos en que participa"
    return "Los proyectos en que participa y su propia carga"


async def senales(db: AsyncSession, actor: Actor) -> SenalesAsistente:
    hoy = date.today()
    visibles = visibilidad.condicion(actor)
    abiertos = [e.value for e in ESTADOS_FINALES]
    lista: list[Senal] = []

    # Proyectos en riesgo (semáforo calculado por avance vs. fechas).
    stmt = select(Proyecto).where(
        Proyecto.semaforo.in_([Semaforo.ROJO.value, Semaforo.AMARILLO.value]), Proyecto.estado_proyecto.not_in(abiertos),
        Proyecto.es_conjunto.is_(False),
    )
    if visibles is not None:
        stmt = stmt.where(visibles)
    for p in (await db.scalars(stmt.limit(MAX_POR_TIPO))).all():
        lista.append(Senal(
            tipo="proyecto_en_riesgo", severidad="alta" if p.semaforo == Semaforo.ROJO.value else "media",
            titulo=f"«{p.nombre_proyecto}» en {p.semaforo.lower()}",
            detalle=f"Avance {p.porcentaje_avance:.0f} %, etapa {p.etapa_actual or '—'}. {p.semaforo_motivo or ''}".strip(),
            id_proyecto=p.id_proyecto, enlace=f"/proyectos/{p.id_proyecto}",
        ))

    # Tareas vencidas y tareas que esperan a dependencias vencidas.
    stmt = (
        select(Tarea, Proyecto.nombre_proyecto)
        .join(Proyecto, Proyecto.id_proyecto == Tarea.id_proyecto)
        .where(Tarea.estado != EstadoTarea.FINALIZADO.value, Tarea.fecha_fin < hoy, Proyecto.estado_proyecto.not_in(abiertos))
        .order_by(Tarea.fecha_fin)
    )
    if visibles is not None:
        stmt = stmt.where(visibles)
    for t, nombre_proyecto in (await db.execute(stmt.limit(MAX_POR_TIPO))).all():
        dias = (hoy - t.fecha_fin).days
        responsable = await db.get(Usuario, t.id_usuario)
        lista.append(Senal(
            tipo="tarea_vencida", severidad="alta" if dias > 3 else "media",
            titulo=f"«{t.titulo}» venció hace {dias} día(s)",
            detalle=f"{nombre_proyecto} · responsable {responsable.nombre if responsable else '—'} · estado {t.estado}",
            id_proyecto=t.id_proyecto, id_tarea=t.id_tarea, id_usuario=t.id_usuario,
            enlace=f"/proyectos/{t.id_proyecto}?tarea={t.id_tarea}",
        ))

    # Bloqueos reportados abiertos (las esperas por dependencias se ven como su propia señal).
    for b in await bloqueo_service.listar_bloqueos(db, actor, abierto=True, limit=200):
        if b.automatico:
            if b.id_tarea is not None:
                lista.append(Senal(
                    tipo="espera_dependencia", severidad="media",
                    titulo=f"«{b.titulo_tarea}» espera a otras tareas desde hace {b.dias_impacto.normalize():f} día(s) hábiles",
                    detalle=f"{b.nombre_proyecto} · {b.descripcion or 'dependencias sin terminar'}",
                    id_proyecto=b.id_proyecto, id_tarea=b.id_tarea, enlace=f"/proyectos/{b.id_proyecto}?tarea={b.id_tarea}",
                ))
            continue
        alto = b.dias_impacto > DIAS_BLOQUEO_ALTO or b.compromiso_vencido
        que = f"«{b.titulo_tarea}»" if b.titulo_tarea else f"la etapa {b.nombre_etapa}"
        lista.append(Senal(
            tipo="bloqueo_abierto", severidad="alta" if alto else "media",
            titulo=f"{que} bloqueada {b.dias_impacto.normalize():f} día(s) hábiles: {b.causa_raiz}",
            detalle=(
                f"{b.nombre_proyecto} · origen {b.responsable_origen}"
                + (f" · resuelve {b.responsable_resolucion}" if b.responsable_resolucion else "")
                + (f" · compromiso {b.fecha_compromiso:%d/%m/%Y}{' (vencido)' if b.compromiso_vencido else ''}" if b.fecha_compromiso else "")
                + (f" · {b.descripcion}" if b.descripcion else "")
            ),
            id_proyecto=b.id_proyecto, id_tarea=b.id_tarea,
            enlace=f"/proyectos/{b.id_proyecto}?tab=bloqueos" if b.id_tarea is None else f"/proyectos/{b.id_proyecto}?tarea={b.id_tarea}",
        ))

    # Desfase grande contra el plan original.
    resumen = await bloqueo_service.resumen(db, actor)
    for t in resumen.tareas_con_desfase:
        if t.desfase_dias >= DESFASE_ALTO:
            lista.append(Senal(
                tipo="desfase", severidad="alta" if t.desfase_dias >= 2 * DESFASE_ALTO else "media",
                titulo=f"«{t.titulo}» va {t.desfase_dias} días hábiles atrás de su plan original",
                detalle=f"{t.nombre_proyecto} · {t.nombre_usuario} · plan {t.fecha_fin_base:%d/%m} → {t.fecha_fin:%d/%m}",
                id_proyecto=t.id_proyecto, id_tarea=t.id_tarea, enlace=f"/proyectos/{t.id_proyecto}?tarea={t.id_tarea}",
            ))

    # Sobrecarga esta semana: quien gestiona ve a su gente; los demás, solo su propia carga.
    if actor.es_admin:
        personas = await usuario_service.listar_usuarios(db, activo=True, limit=200)
    elif actor.rol in (RolSistema.GERENTE, RolSistema.LIDER) and actor.departamento:
        personas = await usuario_service.listar_usuarios(db, departamento=actor.departamento, activo=True, limit=200)
    elif actor.id_usuario is not None:
        personas = [await usuario_service.obtener_usuario(db, actor.id_usuario)]
    else:
        personas = []
    personas = [u for u in personas if u.tipo_recurso != TipoRecurso.ACTIVO.value]
    nombres = {u.id_usuario: u.nombre for u in personas}
    for c in await capacidad_service.calcular(db, personas, hoy, 1):
        s = c.semanas[0]
        if s.utilizacion is not None and s.utilizacion > 100:
            lista.append(Senal(
                tipo="sobrecarga", severidad="alta" if s.utilizacion > 120 else "media",
                titulo=f"{nombres[c.id_usuario]} al {s.utilizacion:.0f} % esta semana",
                detalle=f"{s.horas_asignadas:.1f} h asignadas de {s.horas_disponibles:.1f} h disponibles para proyectos",
                id_usuario=c.id_usuario, enlace=f"/equipo/{c.id_usuario}",
            ))

    lista += await _senales_control(db, actor, hoy, visibles, abiertos)
    lista.sort(key=lambda x: (x.severidad != "alta", x.tipo))
    return SenalesAsistente(generado=calendario.ahora(), alcance=_alcance(actor), senales=lista)


async def _senales_control(db: AsyncSession, actor: Actor, hoy: date, visibles, cerrados: list[str]) -> list[Senal]:
    """Señales del control PMO: costo, fin proyectado, riesgos, decisiones del Product Owner, estatus y horas."""
    lista: list[Senal] = []

    def vis(stmt):
        return stmt if visibles is None else stmt.where(visibles)

    # Costo y fin proyectado (proyectos con etapas y conjuntos).
    proyectos = (await db.scalars(vis(select(Proyecto).where(Proyecto.estado_proyecto.not_in(cerrados))))).all()
    from app.services import desfase_service

    await desfase_service.aplicar(db, proyectos)
    for p in proyectos:
        if p.semaforo_costo in (Semaforo.ROJO.value, Semaforo.AMARILLO.value):
            lista.append(Senal(
                tipo="costo_en_riesgo", severidad="alta" if p.semaforo_costo == Semaforo.ROJO.value else "media",
                titulo=f"«{p.nombre_proyecto}» con costo en {p.semaforo_costo.lower()}",
                detalle=p.semaforo_costo_motivo or "", id_proyecto=p.id_proyecto, enlace=f"/proyectos/{p.id_proyecto}?tab=finanzas",
            ))
        # Mismo desfase que la tabla de proyectos: fin actual contra el plan inicial (ver desfase_service).
        if p.desfase_dias and p.desfase_dias > 0:
            dias = p.desfase_dias
            aprobados = min(p.desfase_aprobado_dias, dias)
            lista.append(Senal(
                tipo="fin_proyectado_tarde", severidad="alta" if dias > FIN_TARDE_ALTO else "media",
                titulo=f"«{p.nombre_proyecto}» terminaría {dias} día(s) hábiles tarde",
                detalle=f"Fin actual {p.fecha_fin_esperada:%d/%m/%Y} vs. plan inicial {p.fecha_plan_inicial:%d/%m/%Y}"
                        + (f" ({aprobados} aceptados con cambios aprobados)" if aprobados else "")
                        + ("" if p.plan_fijado else "; plan sin fijar"),
                id_proyecto=p.id_proyecto, enlace=f"/proyectos/{p.id_proyecto}?tab=control",
            ))
    ids_visibles = {p.id_proyecto: p for p in proyectos}
    if not ids_visibles:
        return lista

    # Riesgos abiertos de severidad alta o con revisión vencida.
    for r in await db.scalars(select(Riesgo).where(Riesgo.id_proyecto.in_(ids_visibles), Riesgo.estado == EstadoRiesgo.ABIERTO.value)):
        severidad = r.probabilidad * r.impacto
        vencida = r.fecha_revision is not None and r.fecha_revision < hoy
        if severidad >= SEVERIDAD_RIESGO_ALTA or vencida:
            lista.append(Senal(
                tipo="riesgo_alto", severidad="alta" if severidad >= SEVERIDAD_RIESGO_ALTA else "media",
                titulo=f"Riesgo «{r.titulo}» (severidad {severidad})" + (" con revisión vencida" if vencida else ""),
                detalle=f"{ids_visibles[r.id_proyecto].nombre_proyecto} · {r.categoria} · estrategia {r.estrategia}"
                        + (f" · {r.plan_respuesta}" if r.plan_respuesta else " · sin plan de respuesta"),
                id_proyecto=r.id_proyecto, id_usuario=r.id_responsable, enlace=f"/proyectos/{r.id_proyecto}?tab=riesgos",
            ))

    # Decisiones pendientes: cambios propuestos y entregables por validar. Altas para quien decide (el Product Owner,
    # o quien gestiona si el Product Owner es externo).
    def decide(p: Proyecto) -> bool:
        return (actor.id_usuario is not None and p.product_owner_id == actor.id_usuario) or (
            p.product_owner_id is None and actor.gestiona_proyecto(p))

    for c in await db.scalars(select(SolicitudCambio).where(
        SolicitudCambio.id_proyecto.in_(ids_visibles), SolicitudCambio.estado == EstadoCambio.PROPUESTA.value
    )):
        p = ids_visibles[c.id_proyecto]
        lista.append(Senal(
            tipo="decision_pendiente", severidad="alta" if decide(p) else "media",
            titulo=f"Cambio por decidir: «{c.titulo}»",
            detalle=f"{p.nombre_proyecto} · {c.tipo} · {c.impacto_dias:+d} días hábiles · propuesto por {c.solicitante_nombre}",
            id_proyecto=c.id_proyecto, enlace=f"/proyectos/{c.id_proyecto}?tab=control",
        ))
    for h in await db.scalars(select(HitoEntregable).where(
        HitoEntregable.id_proyecto.in_(ids_visibles), HitoEntregable.estado_hito == EstadoHito.ENTREGADO.value
    )):
        p = ids_visibles[h.id_proyecto]
        lista.append(Senal(
            tipo="decision_pendiente", severidad="alta" if decide(p) else "media",
            titulo=f"Entregable por validar: «{h.nombre_entregable}»",
            detalle=f"{p.nombre_proyecto} · entregado {h.fecha_entrega_real:%d/%m/%Y}" if h.fecha_entrega_real else p.nombre_proyecto,
            id_proyecto=h.id_proyecto, enlace=f"/proyectos/{h.id_proyecto}?tab=hitos",
        ))

    # Estatus semanal faltante en los proyectos que lidera (de primer nivel).
    lunes = hoy - timedelta(days=hoy.weekday())
    if actor.id_usuario is not None:
        con_reporte = set(await db.scalars(select(ReporteEstatus.id_proyecto).where(ReporteEstatus.semana == lunes)))
        for p in proyectos:
            if p.lider_id == actor.id_usuario and p.id_proyecto_padre is None and p.id_proyecto not in con_reporte:
                lista.append(Senal(
                    tipo="estatus_faltante", severidad="media", titulo=f"Falta el estatus de esta semana de «{p.nombre_proyecto}»",
                    detalle="Logros, próximos pasos y decisiones que necesitas", id_proyecto=p.id_proyecto,
                    enlace=f"/proyectos/{p.id_proyecto}",
                ))

        # Horas sin registrar: tiene tareas iniciadas y no registró nada en los días hábiles ya transcurridos de la semana.
        if hoy > lunes:
            iniciadas = await db.scalar(select(func.count()).where(
                Tarea.id_usuario == actor.id_usuario, Tarea.estado.in_([EstadoTarea.EN_PROGRESO.value, EstadoTarea.EN_REVISION.value]),
                Tarea.id_proveedor.is_(None),
            ))
            registradas = await db.scalar(select(func.coalesce(func.sum(RegistroHoras.horas), 0)).where(
                RegistroHoras.id_usuario == actor.id_usuario, RegistroHoras.fecha >= lunes, RegistroHoras.fecha < hoy,
            ))
            if iniciadas and not registradas:
                lista.append(Senal(
                    tipo="horas_sin_registrar", severidad="media", titulo="No has registrado horas esta semana",
                    detalle=f"Tienes {iniciadas} tarea(s) iniciadas; sin horas, el costo real y el valor ganado se quedan cortos",
                    id_usuario=actor.id_usuario, enlace="/tareas?vista=horas",
                ))
    return lista

