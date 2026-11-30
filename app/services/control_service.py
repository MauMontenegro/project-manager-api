"""Control del plan: pronóstico (ruta crítica), líneas base del proyecto y control de cambios.

Línea base: foto del plan vigente (fechas, horas, presupuesto y, en `detalle`, sus etapas y tareas). Al fijarla, las
fechas vigentes de las tareas abiertas pasan a ser su línea base (el desfase se mide desde ahí). En un conjunto
abarca a sus subproyectos.

Cambios: quien gestiona el proyecto los propone; el Product Owner los aprueba o rechaza (si es externo, quien gestiona
registra su decisión). Al aprobarse:
- `impacto_dias` mueve la fecha comprometida en días hábiles (en un conjunto, la de los subproyectos que terminan al
  último);
- `impacto_horas` ajusta el presupuesto de horas (no en un conjunto: se consolida de sus subproyectos);
- `impacto_monto` ajusta la partida indicada del presupuesto en dinero, si esa partida está definida;
- se fija una nueva línea base del proyecto ligada al cambio (las tareas conservan la suya).
"""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.configuracion import ConfiguracionLaboral
from app.models.control import LineaBaseProyecto, SolicitudCambio
from app.models.enums import EstadoCambio, EstadoProyecto, EstadoTarea, PartidaPresupuesto
from app.models.operacion import EtapaProyecto, Tarea
from app.models.proyecto import Proyecto
from app.schemas.control import (
    CambioIn, CambioRead, CambioUpdate, DecisionCambioIn, LineaBaseIn, LineaBaseRead, LineasBase, PronosticoRead,
    TareaPronosticoRead,
)
from app.services import (
    auditoria_service, calendario, configuracion_service, conjunto_service, finanzas_service, pronostico_service, semaforo_service,
    historial_fechas_service, tarea_service, visibilidad,
)

MSG_GESTION = "Solo el líder del proyecto, el Gerente de su departamento o el Administrador gestionan su plan"
MSG_PO = "Solo el Product Owner del proyecto (o quien lo gestiona, si el Product Owner es externo) decide los cambios"
PARTIDA_CAMPO = {
    PartidaPresupuesto.MANO_OBRA.value: "presupuesto_mano_obra",
    PartidaPresupuesto.PROVEEDORES.value: "presupuesto_proveedores",
    PartidaPresupuesto.OTROS.value: "presupuesto_otros",
}


async def _proyecto(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    return proyecto


def _abierto(proyecto: Proyecto) -> None:
    if EstadoProyecto(proyecto.estado_proyecto) in ESTADOS_FINALES:
        raise BusinessRuleError(f"El proyecto está '{proyecto.estado_proyecto}': su plan ya no admite cambios")


async def _gestionable(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.gestiona_proyecto(proyecto), MSG_GESTION)
    _abierto(proyecto)
    return proyecto


def sumar_habiles(config: ConfiguracionLaboral, dia: date, n: int) -> date:
    paso = 1 if n >= 0 else -1
    while n:
        dia += timedelta(days=paso)
        if calendario.es_habil(config, dia):
            n -= paso
    return dia


# ---------- Pronóstico ----------
async def pronostico(db: AsyncSession, actor: Actor, id_proyecto: int) -> PronosticoRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    config = await configuracion_service.obtener(db)
    p = await pronostico_service.calcular(db, proyecto, config=config)
    ids = set(await finanzas_service.alcance(db, proyecto))
    fin = p.fin_de(proyecto)
    leer = lambda t: TareaPronosticoRead(**t.__dict__)  # noqa: E731
    return PronosticoRead(
        fecha_proyectada=fin, fecha_comprometida=proyecto.fecha_comprometida,
        desfase_dias=calendario.dias_habiles_entre(config, proyecto.fecha_comprometida, fin) if fin and proyecto.fecha_comprometida else None,
        ruta_critica=[leer(t) for t in p.ruta_critica(ids)],
        tareas=[leer(t) for t in sorted(p.tareas, key=lambda t: t.fin_proyectado)
                if t.id_proyecto in ids and t.estado != EstadoTarea.FINALIZADO.value],
    )


# ---------- Líneas base ----------
async def _foto(db: AsyncSession, proyecto: Proyecto) -> dict:
    ids = await finanzas_service.alcance(db, proyecto)
    etapas = await db.scalars(select(EtapaProyecto).where(EtapaProyecto.id_proyecto.in_(ids)).order_by(EtapaProyecto.id_proyecto, EtapaProyecto.orden_secuencia))
    tareas = await db.scalars(select(Tarea).where(Tarea.id_proyecto.in_(ids)).order_by(Tarea.fecha_inicio))
    raiz = proyecto if proyecto.id_proyecto_padre is None else await db.get(Proyecto, proyecto.id_proyecto_padre)
    lista_tareas = [
        {"id_tarea": t.id_tarea, "id_proyecto": t.id_proyecto, "titulo": t.titulo, "inicio": t.fecha_inicio.isoformat(),
         "fin": t.fecha_fin.isoformat(), "horas": str(t.horas_asignadas), "estado": t.estado}
        for t in tareas
    ]
    return {
        "fecha_inicio": proyecto.fecha_inicio, "fecha_comprometida": proyecto.fecha_comprometida,
        "horas_planeadas": sum((Decimal(t["horas"]) for t in lista_tareas), Decimal(0)),
        "presupuesto_total": raiz.presupuesto_total if raiz is proyecto else None,
        "detalle": {
            "etapas": [
                {"id_etapa": e.id_etapa, "id_proyecto": e.id_proyecto, "nombre": e.nombre_etapa,
                 "inicio": e.fecha_inicio_est.isoformat() if e.fecha_inicio_est else None,
                 "fin": e.fecha_fin_est.isoformat() if e.fecha_fin_est else None, "horas": str(e.horas_estimadas)}
                for e in etapas
            ],
            "tareas": lista_tareas,
        },
    }


def _leer_base(lb: LineaBaseProyecto) -> LineaBaseRead:
    return LineaBaseRead(
        id_linea_base=lb.id_linea_base, version=lb.version, fecha=lb.fecha, motivo=lb.motivo,
        registrado_por_nombre=lb.registrado_por_nombre, id_cambio=lb.id_cambio, fecha_inicio=lb.fecha_inicio,
        fecha_comprometida=lb.fecha_comprometida, horas_planeadas=lb.horas_planeadas, presupuesto_total=lb.presupuesto_total,
        num_tareas=len(lb.detalle.get("tareas", [])),
    )


async def lineas_base(db: AsyncSession, actor: Actor, id_proyecto: int) -> LineasBase:
    proyecto = await _proyecto(db, actor, id_proyecto)
    versiones = list(await db.scalars(
        select(LineaBaseProyecto).where(LineaBaseProyecto.id_proyecto == id_proyecto).order_by(LineaBaseProyecto.version.desc())
    ))
    foto = await _foto(db, proyecto)
    actual = LineaBaseRead(
        id_linea_base=0, version=0, fecha=datetime.now(UTC), motivo="Plan vigente", registrado_por_nombre="",
        id_cambio=None, fecha_inicio=foto["fecha_inicio"], fecha_comprometida=foto["fecha_comprometida"],
        horas_planeadas=foto["horas_planeadas"], presupuesto_total=foto["presupuesto_total"],
        num_tareas=len(foto["detalle"]["tareas"]),
    )
    ve = actor.ve_costos
    leidas = [_leer_base(v) for v in versiones]
    if not ve:
        for x in [*leidas, actual]:
            x.presupuesto_total = None
    return LineasBase(versiones=leidas, actual=actual)


async def _fijar(db: AsyncSession, actor: Actor, proyecto: Proyecto, motivo: str, *, actualizar_tareas: bool, id_cambio: int | None = None) -> LineaBaseProyecto:
    await db.flush()
    version = (await db.scalar(select(func.max(LineaBaseProyecto.version)).where(LineaBaseProyecto.id_proyecto == proyecto.id_proyecto)) or 0) + 1
    foto = await _foto(db, proyecto)
    lb = LineaBaseProyecto(
        id_proyecto=proyecto.id_proyecto, version=version, motivo=motivo, id_usuario=actor.id_usuario,
        registrado_por_nombre=actor.nombre, id_cambio=id_cambio, **foto,
    )
    db.add(lb)
    if actualizar_tareas:
        ids = await finanzas_service.alcance(db, proyecto)
        for t in await db.scalars(select(Tarea).where(Tarea.id_proyecto.in_(ids), Tarea.estado != EstadoTarea.FINALIZADO.value)):
            t.fecha_inicio_base, t.fecha_fin_base = t.fecha_inicio, t.fecha_fin
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion="edicion",
        resumen=f"Línea base v{version}: {motivo}",
    )
    return lb


async def fijar_linea_base(db: AsyncSession, actor: Actor, id_proyecto: int, data: LineaBaseIn) -> LineaBaseRead:
    proyecto = await _gestionable(db, actor, id_proyecto)
    lb = await _fijar(db, actor, proyecto, data.motivo, actualizar_tareas=data.actualizar_tareas)
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    return _leer_base(lb)


# ---------- Cambios ----------
def _leer_cambio(c: SolicitudCambio, ve_montos: bool) -> CambioRead:
    leido = CambioRead.model_validate(c)
    if not ve_montos:
        leido.impacto_monto = None
    return leido


async def _cambio(db: AsyncSession, id_proyecto: int, id_cambio: int) -> SolicitudCambio:
    cambio = await db.get(SolicitudCambio, id_cambio)
    if cambio is None or cambio.id_proyecto != id_proyecto:
        raise NotFoundError(f"El cambio {id_cambio} no existe en el proyecto {id_proyecto}")
    return cambio


async def listar_cambios(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[CambioRead]:
    await _proyecto(db, actor, id_proyecto)
    filas = await db.scalars(select(SolicitudCambio).where(SolicitudCambio.id_proyecto == id_proyecto).order_by(SolicitudCambio.fecha_solicitud.desc()))
    return [_leer_cambio(c, actor.ve_costos) for c in filas]


async def crear_cambio(db: AsyncSession, actor: Actor, id_proyecto: int, data: CambioIn) -> CambioRead:
    proyecto = await _gestionable(db, actor, id_proyecto)
    if data.impacto_monto and not actor.ve_costos:
        raise BusinessRuleError("Solo el Gerente o el Administrador proponen impactos en dinero")
    cambio = SolicitudCambio(
        id_proyecto=id_proyecto, id_solicitante=actor.id_usuario, solicitante_nombre=actor.nombre,
        **{**data.model_dump(), "tipo": data.tipo.value, "partida": data.partida.value},
    )
    db.add(cambio)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion="edicion",
                                resumen=f"Propuso el cambio «{data.titulo}» ({data.tipo.value})")
    await db.commit()
    return _leer_cambio(cambio, actor.ve_costos)


async def actualizar_cambio(db: AsyncSession, actor: Actor, id_proyecto: int, id_cambio: int, data: CambioUpdate) -> CambioRead:
    await _gestionable(db, actor, id_proyecto)
    cambio = await _cambio(db, id_proyecto, id_cambio)
    if cambio.estado != EstadoCambio.PROPUESTA.value:
        raise BusinessRuleError(f"El cambio ya está '{cambio.estado}'")
    for campo, valor in data.model_dump(exclude_unset=True).items():
        if valor is None and campo != "justificacion":
            raise BusinessRuleError(f"{campo} no puede ser nulo")
        if campo == "impacto_monto" and not actor.ve_costos:
            raise BusinessRuleError("Solo el Gerente o el Administrador proponen impactos en dinero")
        setattr(cambio, campo, valor.value if hasattr(valor, "value") else valor)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Editó el cambio propuesto «{cambio.titulo}»")
    await db.commit()
    return _leer_cambio(cambio, actor.ve_costos)


async def eliminar_cambio(db: AsyncSession, actor: Actor, id_proyecto: int, id_cambio: int) -> None:
    await _gestionable(db, actor, id_proyecto)
    cambio = await _cambio(db, id_proyecto, id_cambio)
    if cambio.estado != EstadoCambio.PROPUESTA.value:
        raise BusinessRuleError("Solo se eliminan cambios aún propuestos: los decididos son historia del proyecto")
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="baja",
                                resumen=f"Retiró el cambio propuesto «{cambio.titulo}»")
    await db.delete(cambio)
    await db.commit()


async def _aplicar(db: AsyncSession, actor: Actor, proyecto: Proyecto, cambio: SolicitudCambio) -> list[str]:
    config = await configuracion_service.obtener(db)
    hechos: list[str] = []
    if cambio.impacto_dias:
        if proyecto.es_conjunto:
            fin = proyecto.fecha_comprometida
            hijos = list(await db.scalars(select(Proyecto).where(Proyecto.id_proyecto_padre == proyecto.id_proyecto)))
            # El conjunto y los subproyectos que compartían su fecha comprometida.
            destino = [proyecto, *(h for h in hijos if h.fecha_comprometida and h.fecha_comprometida == fin)]
        else:
            destino = [proyecto]
        for p in destino:
            if p.fecha_comprometida is None:
                continue
            antes = {c: getattr(p, c) for c in historial_fechas_service.CAMPOS}
            p.fecha_comprometida = sumar_habiles(config, p.fecha_comprometida, cambio.impacto_dias)
            if p.fecha_tentativa and p.fecha_tentativa < p.fecha_comprometida:
                p.fecha_tentativa = p.fecha_comprometida
            for campo, anterior in antes.items():
                historial_fechas_service.registrar(db, actor, p, campo, anterior, getattr(p, campo), cambio.descripcion,
                                                   id_solicitud_cambio=cambio.id_cambio)
            await tarea_service.validar_proyecto_contra_tareas(db, p)
        if destino:
            hechos.append(f"fecha comprometida {cambio.impacto_dias:+d} días hábiles")
    if cambio.impacto_horas and not proyecto.es_conjunto:
        proyecto.horas_presupuestadas = max(Decimal(0), (proyecto.horas_presupuestadas or Decimal(0)) + cambio.impacto_horas)
        proyecto.horas_presupuestadas_manual = True
        await tarea_service.validar_proyecto_contra_tareas(db, proyecto)
        hechos.append(f"presupuesto de horas {cambio.impacto_horas:+} h")
    if cambio.impacto_monto:
        raiz = proyecto if proyecto.id_proyecto_padre is None else await db.get(Proyecto, proyecto.id_proyecto_padre)
        campo = PARTIDA_CAMPO[cambio.partida]
        actual = getattr(raiz, campo)
        if actual is not None:
            setattr(raiz, campo, max(Decimal(0), actual + cambio.impacto_monto))
            hechos.append(f"presupuesto de {cambio.partida.lower()} {cambio.impacto_monto:+,.2f}")
    return hechos


async def decidir_cambio(db: AsyncSession, actor: Actor, id_proyecto: int, id_cambio: int, data: DecisionCambioIn) -> CambioRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    _abierto(proyecto)
    es_po = actor.id_usuario is not None and proyecto.product_owner_id == actor.id_usuario
    exigir(es_po or (proyecto.product_owner_id is None and actor.gestiona_proyecto(proyecto)) or actor.alcance_total, MSG_PO)
    cambio = await _cambio(db, id_proyecto, id_cambio)
    if cambio.estado != EstadoCambio.PROPUESTA.value:
        raise BusinessRuleError(f"El cambio ya está '{cambio.estado}'")
    cambio.estado = (EstadoCambio.APROBADA if data.aprobar else EstadoCambio.RECHAZADA).value
    cambio.fecha_revision = datetime.now(UTC)
    cambio.comentario_revision = data.comentario
    externo = proyecto.product_owner_nombre if proyecto.product_owner_id is None and proyecto.product_owner_nombre else None
    cambio.revisado_por_nombre = f"{actor.nombre} (por {externo})" if externo and not es_po else actor.nombre
    resumen = f"{'Aprobó' if data.aprobar else 'Rechazó'} el cambio «{cambio.titulo}»"
    if data.aprobar:
        hechos = await _aplicar(db, actor, proyecto, cambio)
        if proyecto.es_conjunto:  # sus fechas se consolidan de los subproyectos que se acaban de mover
            await conjunto_service.consolidar(db, proyecto)
        # Las tareas conservan su línea base: los atrasos que ya traían siguen explicándose por sus bloqueos.
        await _fijar(db, actor, proyecto, f"Cambio aprobado: {cambio.titulo}", actualizar_tareas=False, id_cambio=cambio.id_cambio)
        if hechos:
            resumen += ": " + ", ".join(hechos)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion="edicion", resumen=resumen)
    await semaforo_service.recalcular(db, proyecto)
    if proyecto.es_conjunto:
        for h in await db.scalars(select(Proyecto).where(Proyecto.id_proyecto_padre == proyecto.id_proyecto)):
            await semaforo_service.recalcular(db, h)
    await db.commit()
    return _leer_cambio(cambio, actor.ve_costos)
