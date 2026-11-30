"""Demanda (solicitudes de proyecto) y portafolio.

- Cualquiera registra una solicitud (queda como solicitante): nace como `Borrador`, que solo ve él y puede editar,
  adjuntarle archivos o eliminar. Al enviarla pasa a `Solicitado`: Gerentes, Director y Administrador la ven y reciben
  un aviso en la campana, que se cierra para todos al resolverla.
- Enviada, su título, necesidad, empresa y área quedan fijos para todos. El solicitante solo la retira (`Retirada`, no se borra) mientras está `Solicitado`.
- El estado no se elige a mano: pasa a `En Análisis` cuando un evaluador la abre (`revisar`) y vuelve ahí si se reabre una
  rechazada. Los evaluadores capturan departamentos, tipo de proyecto (catálogo) y notas; las horas se estiman al
  planear el proyecto, ya no aquí. Cualquiera de ellos la aprueba con sus departamentos asignados nombrando a un
  encargado (`Aprobada`, «Por armar»: el proyecto aún no existe), o la rechaza con un motivo en sus notas. El
  solicitante recibe un aviso en la campana en ambos casos y el encargado uno para armar el proyecto.
- Por armar, los evaluadores aún cambian al encargado o la rechazan. El proyecto lo crea (con `id_solicitud`) su
  encargado o un evaluador, con el encargado como líder; entonces pasa a `En Ejecución`.
- Puntaje (0–100) = 35 % valor de negocio + 25 % urgencia + 20 % riesgo de no hacerlo + 20 % alineación estratégica,
  cada criterio de 1 a 5. Nulo si falta alguno. Ya no se captura ni se exige para aprobar: queda por las anteriores.
- Demanda vs. capacidad por departamento y mes: capacidad planificable de su gente (sin ausencias), horas ya
  comprometidas en tareas abiertas y horas de solicitudes en análisis (repartidas
  de este mes a su fecha deseada, o en tres meses si no tiene; en partes iguales entre sus departamentos).
"""
import logging
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.demanda import AvisoSolicitud, SolicitudDemanda, TipoProyecto
from app.models.enums import DepartamentoProyecto, EstadoDemanda, RolSistema, TipoAvisoSolicitud, TipoRecurso
from app.models.organizacion import Area, Empresa, Usuario
from app.models.proyecto import Proyecto
from app.schemas.control import AprobarSolicitudIn, CapacidadDepartamento, MesCapacidad, SolicitudIn, SolicitudRead, SolicitudUpdate
from app.services import almacenamiento, auditoria_service, calendario, capacidad_service, configuracion_service

PESOS = {"valor_negocio": Decimal("0.35"), "urgencia": Decimal("0.25"), "riesgo_no_hacer": Decimal("0.20"), "alineacion_estrategica": Decimal("0.20")}
# Lo que escribió quien la registró: al enviarla ya nadie lo cambia, ni los evaluadores.
CAMPOS_BASE = ("titulo", "descripcion_necesidad", "id_empresa", "id_area")
CAMPOS_ANALISIS = {"departamentos", "id_tipo_proyecto", "horas_estimadas", "valor_negocio", "urgencia", "riesgo_no_hacer", "alineacion_estrategica", "notas_analisis", "estado_demanda"}
EN_CARTERA = (EstadoDemanda.EN_ANALISIS.value,)
# Esperando la decisión de un evaluador: solo aquí cuentan los días en espera.
EN_EVALUACION = (EstadoDemanda.SOLICITADO.value, EstadoDemanda.EN_ANALISIS.value)
APROBADA = EstadoDemanda.APROBADA.value
BORRADOR = EstadoDemanda.BORRADOR.value
RESUELTAS = (EstadoDemanda.EN_EJECUCION.value, EstadoDemanda.RECHAZADO.value, EstadoDemanda.RETIRADA.value)
CERO = Decimal("0.0")
log = logging.getLogger(__name__)


def puntaje(s: SolicitudDemanda) -> Decimal | None:
    valores = {c: getattr(s, c) for c in PESOS}
    if any(v is None for v in valores.values()):
        return None
    return sum((PESOS[c] * Decimal(v - 1) / 4 * 100 for c, v in valores.items()), Decimal(0)).quantize(Decimal("0.1"))


def puede_armar(actor: Actor, s: SolicitudDemanda) -> bool:
    """Crear el proyecto de una solicitud aprobada: su encargado o cualquier evaluador."""
    return actor.gestiona_equipo or (actor.id_usuario is not None and actor.id_usuario == s.id_encargado)


def admite_adjuntos(actor: Actor, s: SolicitudDemanda) -> bool:
    """Subir o quitar adjuntos: el solicitante mientras es borrador; los evaluadores mientras no se resuelve."""
    if s.estado_demanda in RESUELTAS:
        return False
    if s.estado_demanda == BORRADOR:
        return s.id_usuario_solicitante == actor.id_usuario
    return actor.gestiona_equipo


def _valor(v):
    """Enums (o listas de enums) a su valor guardado; los departamentos, sin repetir y en orden."""
    if isinstance(v, list):
        return list(dict.fromkeys(x.value if hasattr(x, "value") else x for x in v))
    return v.value if hasattr(v, "value") else v


def faltantes_analisis(s: SolicitudDemanda) -> list[str]:
    """Lo que falta para poder aprobarla."""
    return [] if s.departamentos else ["departamento DTI"]


_CALCULADOS = {"puntaje", "faltantes_analisis", "departamento_solicitante", "dias_espera", "id_proyecto", "estado_proyecto", "avance_proyecto"}


async def _leer(db: AsyncSession, filas: list[SolicitudDemanda]) -> list[SolicitudRead]:
    """Con lo calculado: puntaje, análisis pendiente, departamento de quien la propuso, días hábiles en espera
    (mientras no se resuelve) y, ya aprobada, el estatus y el avance de su proyecto."""
    if not filas:
        return []
    ids = [s.id_solicitud for s in filas]
    proyectos = {
        r.id_solicitud: r for r in await db.execute(
            select(Proyecto.id_solicitud, Proyecto.id_proyecto, Proyecto.estado_proyecto, Proyecto.porcentaje_avance)
            .where(Proyecto.id_solicitud.in_(ids))
        )
    }
    deptos = dict((await db.execute(
        select(Usuario.id_usuario, Usuario.departamento).where(Usuario.id_usuario.in_({s.id_usuario_solicitante for s in filas}))
    )).all())
    config, hoy = await configuracion_service.obtener(db), calendario.hoy()
    salida = []
    for s in filas:
        p = proyectos.get(s.id_solicitud)
        abierta = s.estado_demanda not in RESUELTAS
        en_espera = s.estado_demanda in EN_EVALUACION
        salida.append(SolicitudRead(
            **{c: getattr(s, c) for c in SolicitudRead.model_fields if c not in _CALCULADOS},
            puntaje=puntaje(s), faltantes_analisis=faltantes_analisis(s) if abierta else [],
            departamento_solicitante=deptos.get(s.id_usuario_solicitante),
            dias_espera=calendario.dias_habiles_entre(config, calendario.fecha_local(s.fecha_solicitud), hoy) if en_espera else None,
            id_proyecto=p.id_proyecto if p else None, estado_proyecto=p.estado_proyecto if p else None,
            avance_proyecto=p.porcentaje_avance if p else None,
        ))
    return salida


async def leer(db: AsyncSession, s: SolicitudDemanda) -> SolicitudRead:
    return (await _leer(db, [s]))[0]


async def listar(db: AsyncSession, actor: Actor) -> list[SolicitudRead]:
    stmt = select(SolicitudDemanda)
    if not actor.gestiona_equipo:
        # Las suyas y las que le toca armar.
        stmt = stmt.where(or_(SolicitudDemanda.id_usuario_solicitante == actor.id_usuario, SolicitudDemanda.id_encargado == actor.id_usuario))
    else:
        stmt = stmt.where(or_(SolicitudDemanda.estado_demanda != BORRADOR, SolicitudDemanda.id_usuario_solicitante == actor.id_usuario))
    leidas = await _leer(db, list(await db.scalars(stmt)))
    return sorted(leidas, key=lambda s: s.fecha_solicitud)


async def _validar_area(db: AsyncSession, id_empresa: int, id_area: int) -> None:
    if await db.get(Empresa, id_empresa) is None:
        raise NotFoundError(f"Empresa con id {id_empresa} no existe")
    area = await db.get(Area, id_area)
    if area is None or area.id_empresa != id_empresa:
        raise BusinessRuleError("El área no pertenece a la empresa")


async def _avisar_evaluadores(db: AsyncSession, s: SolicitudDemanda) -> None:
    """Un aviso por cada Gerente, Director y Administrador activo, aunque sea quien la registró."""
    evaluadores = await db.scalars(
        select(Usuario.id_usuario).where(
            Usuario.activo.is_(True),
            Usuario.rol.in_((RolSistema.ADMINISTRADOR.value, RolSistema.DIRECTOR.value, RolSistema.GERENTE.value)),
        )
    )
    db.add_all(AvisoSolicitud(id_solicitud=s.id_solicitud, id_usuario=u) for u in evaluadores)


async def cerrar_avisos(db: AsyncSession, id_solicitud: int) -> None:
    """Resuelta la solicitud, ya no hay nada que evaluar: sus avisos pendientes quedan leídos. No hace commit."""
    await db.execute(
        update(AvisoSolicitud)
        .where(AvisoSolicitud.id_solicitud == id_solicitud, AvisoSolicitud.tipo == TipoAvisoSolicitud.EVALUAR.value,
               AvisoSolicitud.leida.is_(False))
        .values(leida=True, fecha_leida=datetime.now(UTC))
    )


async def _avisar(db: AsyncSession, id_solicitud: int, id_usuario: int, tipo: TipoAvisoSolicitud) -> None:
    """Si ya tenía ese aviso (se reabrió y se resolvió igual, o se le reasignó), vuelve a quedar sin leer con la fecha
    de ahora. No hace commit."""
    aviso = await db.scalar(select(AvisoSolicitud).where(
        AvisoSolicitud.id_solicitud == id_solicitud, AvisoSolicitud.id_usuario == id_usuario, AvisoSolicitud.tipo == tipo.value,
    ))
    if aviso is None:
        db.add(AvisoSolicitud(id_solicitud=id_solicitud, id_usuario=id_usuario, tipo=tipo.value))
    else:
        aviso.leida, aviso.fecha_leida, aviso.fecha = False, None, datetime.now(UTC)


async def avisar_solicitante(db: AsyncSession, s: SolicitudDemanda, tipo: TipoAvisoSolicitud) -> None:
    """Le dice a quien la registró cómo se resolvió. No hace commit."""
    await _avisar(db, s.id_solicitud, s.id_usuario_solicitante, tipo)


async def cerrar_aviso_encargado(db: AsyncSession, id_solicitud: int) -> None:
    """Ya no hay nada que armar (se armó, se rechazó o cambió de encargado): sus avisos `Asignada` quedan leídos. No
    hace commit."""
    await db.execute(
        update(AvisoSolicitud)
        .where(AvisoSolicitud.id_solicitud == id_solicitud, AvisoSolicitud.tipo == TipoAvisoSolicitud.ASIGNADA.value,
               AvisoSolicitud.leida.is_(False))
        .values(leida=True, fecha_leida=datetime.now(UTC))
    )


async def crear(db: AsyncSession, actor: Actor, data: SolicitudIn) -> SolicitudRead:
    if actor.id_usuario is None:
        raise BusinessRuleError("Solo una persona del sistema registra solicitudes")
    await _validar_area(db, data.id_empresa, data.id_area)
    valores = data.model_dump()
    if not actor.gestiona_equipo:
        for c in CAMPOS_ANALISIS - {"estado_demanda"}:
            if c != "departamentos":
                valores[c] = None
    s = SolicitudDemanda(
        id_usuario_solicitante=actor.id_usuario, estado_demanda=BORRADOR,
        **{k: _valor(v) for k, v in valores.items()},
    )
    db.add(s)
    await db.flush()
    auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="alta", resumen=f"Borrador de solicitud «{data.titulo}»")
    await db.commit()
    await db.refresh(s)
    return await leer(db, s)


async def obtener(db: AsyncSession, actor: Actor, id_solicitud: int) -> SolicitudDemanda:
    """La solicitud si quien consulta la puede ver (la registró o, ya enviada, la evalúa); si no, `404`."""
    s = await db.get(SolicitudDemanda, id_solicitud)
    if s is None or not (
        s.id_usuario_solicitante == actor.id_usuario or (actor.gestiona_equipo and s.estado_demanda != BORRADOR)
        or (actor.id_usuario is not None and s.id_encargado == actor.id_usuario)
    ):
        raise NotFoundError(f"Solicitud con id {id_solicitud} no existe")
    return s


async def actualizar(db: AsyncSession, actor: Actor, id_solicitud: int, data: SolicitudUpdate) -> SolicitudRead:
    s = await obtener(db, actor, id_solicitud)
    cambios = data.model_dump(exclude_unset=True)
    if s.estado_demanda == BORRADOR:
        # Su autor la edita aunque sea evaluador; el análisis empieza cuando la envía.
        exigir(not CAMPOS_ANALISIS & cambios.keys(), "Envía la solicitud antes de analizarla")
    elif not actor.gestiona_equipo:
        raise BusinessRuleError("La solicitud ya se envió: solo la editan los evaluadores")
    else:
        cambia = [c for c in CAMPOS_BASE if c in cambios and cambios[c] != getattr(s, c)]
        if cambia:
            raise BusinessRuleError("La solicitud ya se envió: su título, necesidad, empresa y área no se modifican")
    if s.estado_demanda == EstadoDemanda.RETIRADA.value:
        raise BusinessRuleError("La solicitud fue retirada por quien la registró")
    if s.estado_demanda == EstadoDemanda.EN_EJECUCION.value and "estado_demanda" in cambios:
        raise BusinessRuleError("La solicitud ya es un proyecto")
    reabre = cambios.get("estado_demanda") == EstadoDemanda.EN_ANALISIS and s.estado_demanda != EstadoDemanda.EN_ANALISIS.value
    if reabre and s.estado_demanda != EstadoDemanda.RECHAZADO.value:
        raise BusinessRuleError("«En Análisis» se asigna al abrir la solicitud; a mano solo se reabre una rechazada")
    for campo in CAMPOS_BASE:
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")
    if cambios.get("id_tipo_proyecto") is not None and await db.get(TipoProyecto, cambios["id_tipo_proyecto"]) is None:
        raise NotFoundError(f"Tipo de proyecto con id {cambios['id_tipo_proyecto']} no existe")
    if {"id_empresa", "id_area"} & cambios.keys():
        await _validar_area(db, cambios.get("id_empresa", s.id_empresa), cambios.get("id_area", s.id_area))
    rechaza = cambios.get("estado_demanda") == EstadoDemanda.RECHAZADO and s.estado_demanda != EstadoDemanda.RECHAZADO.value
    if rechaza:
        if not (cambios.get("notas_analisis", s.notas_analisis) or "").strip():
            raise BusinessRuleError("Indica el motivo del rechazo en las notas del análisis")
        await cerrar_avisos(db, s.id_solicitud)
        await cerrar_aviso_encargado(db, s.id_solicitud)
        await avisar_solicitante(db, s, TipoAvisoSolicitud.RECHAZADA)
    if "departamentos" in cambios and cambios["departamentos"] is None:
        cambios["departamentos"] = []
    for campo, valor in cambios.items():
        setattr(s, campo, _valor(valor))
    if rechaza:
        auditoria_service.registrar(
            db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="edicion",
            resumen=f"Rechazó la solicitud «{s.titulo}»: {s.notas_analisis}",
        )
    if reabre:
        auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="edicion", resumen=f"Reabrió la solicitud «{s.titulo}»")
    await db.commit()
    return await leer(db, s)


async def enviar(db: AsyncSession, actor: Actor, id_solicitud: int) -> SolicitudRead:
    """Solo quien la registró: el borrador pasa a `Solicitado`, cuenta su espera desde ahora y avisa a los evaluadores."""
    s = await obtener(db, actor, id_solicitud)
    exigir(s.id_usuario_solicitante == actor.id_usuario, "Solo quien registró la solicitud puede enviarla")
    if s.estado_demanda != BORRADOR:
        raise BusinessRuleError("La solicitud ya se envió")
    s.estado_demanda, s.fecha_solicitud = EstadoDemanda.SOLICITADO.value, datetime.now(UTC)
    await _avisar_evaluadores(db, s)
    auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="edicion", resumen=f"Envió la solicitud «{s.titulo}»")
    await db.commit()
    return await leer(db, s)


async def revisar(db: AsyncSession, actor: Actor, id_solicitud: int) -> SolicitudRead:
    """Un evaluador la abrió: si nadie lo había hecho, pasa de `Solicitado` a `En Análisis` y el solicitante ya no
    puede retirarla. En cualquier otro estado no cambia nada."""
    s = await obtener(db, actor, id_solicitud)
    exigir(actor.gestiona_equipo, "Solo Gerentes, Director y Administrador evalúan solicitudes")
    if s.estado_demanda == EstadoDemanda.SOLICITADO.value:
        s.estado_demanda = EstadoDemanda.EN_ANALISIS.value
        auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="edicion", resumen=f"Empezó a analizar la solicitud «{s.titulo}»")
        await db.commit()
    return await leer(db, s)


async def aprobar(db: AsyncSession, actor: Actor, id_solicitud: int, data: AprobarSolicitudIn) -> SolicitudRead:
    """Un evaluador la aprueba nombrando a su encargado: pasa a `Aprobada` sin crear el proyecto, avisa al solicitante
    y al encargado. Ya aprobada, solo cambia al encargado (el anterior deja de tener el aviso pendiente)."""
    s = await obtener(db, actor, id_solicitud)
    exigir(actor.gestiona_equipo, "Solo Gerentes, Director y Administrador aprueban solicitudes")
    if s.estado_demanda not in (*EN_EVALUACION, APROBADA):
        raise BusinessRuleError(f"La solicitud está «{s.estado_demanda}»: no se puede aprobar")
    if faltan := faltantes_analisis(s):
        raise BusinessRuleError(f"Completa el análisis de la solicitud antes de aprobarla: falta {', '.join(faltan)}")
    encargado = await db.get(Usuario, data.id_encargado)
    if encargado is None:
        raise NotFoundError(f"Persona con id {data.id_encargado} no existe")
    if not encargado.activo or encargado.tipo_recurso == TipoRecurso.ACTIVO.value:
        raise BusinessRuleError(f"'{encargado.nombre}' no puede ser encargado: debe ser una persona activa")

    if s.estado_demanda == APROBADA:
        if s.id_encargado != encargado.id_usuario:
            await cerrar_aviso_encargado(db, s.id_solicitud)
            resumen = f"Cambió el encargado de «{s.titulo}» a {encargado.nombre}"
        else:
            resumen = None
    else:
        await cerrar_avisos(db, s.id_solicitud)
        await avisar_solicitante(db, s, TipoAvisoSolicitud.APROBADA)
        resumen = f"Aprobó la solicitud «{s.titulo}»; encargado: {encargado.nombre}"
    s.estado_demanda, s.id_encargado = APROBADA, encargado.id_usuario
    await _avisar(db, s.id_solicitud, encargado.id_usuario, TipoAvisoSolicitud.ASIGNADA)
    if resumen:
        auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="edicion", resumen=resumen)
    await db.commit()
    return await leer(db, s)


async def eliminar_borrador(db: AsyncSession, actor: Actor, id_solicitud: int) -> None:
    """Solo quien la registró y mientras es borrador: se borra con sus adjuntos (base y bucket)."""
    s = await obtener(db, actor, id_solicitud)
    exigir(s.id_usuario_solicitante == actor.id_usuario, "Solo quien registró la solicitud puede eliminarla")
    if s.estado_demanda != BORRADOR:
        raise BusinessRuleError("La solicitud ya se envió: retírala en lugar de eliminarla")
    auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="baja", resumen=f"Eliminó el borrador «{s.titulo}»")
    await db.delete(s)  # sus documentos se van en cascada
    await db.commit()
    try:
        await almacenamiento.borrar_prefijo(f"solicitudes/{id_solicitud}/")
    except Exception:  # noqa: BLE001 — el borrador ya no existe; los objetos quedan huérfanos en el bucket
        log.warning("No se pudieron borrar del bucket los adjuntos del borrador %s", id_solicitud, exc_info=True)


async def retirar(db: AsyncSession, actor: Actor, id_solicitud: int) -> SolicitudRead:
    """Solo quien la registró y mientras nadie la ha tomado. No se borra: queda como `Retirada`."""
    s = await obtener(db, actor, id_solicitud)
    exigir(s.id_usuario_solicitante == actor.id_usuario, "Solo quien registró la solicitud puede retirarla")
    if s.estado_demanda != EstadoDemanda.SOLICITADO.value:
        raise BusinessRuleError("La solicitud ya está en análisis: pide a un Gerente que la rechace si ya no procede")
    s.estado_demanda = EstadoDemanda.RETIRADA.value
    await cerrar_avisos(db, s.id_solicitud)
    auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="baja", resumen=f"Retiró la solicitud «{s.titulo}»")
    await db.commit()
    return await leer(db, s)


# ---------- Demanda vs. capacidad ----------
def _mes(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _meses(desde: date, n: int) -> list[str]:
    y, m, salida = desde.year, desde.month, []
    for _ in range(n):
        salida.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return salida


async def capacidad_vs_demanda(db: AsyncSession, actor: Actor, meses: int = 6) -> list[CapacidadDepartamento]:
    exigir(actor.gestiona_equipo, "Solo el Gerente o el Administrador ven la capacidad del portafolio")
    hoy = calendario.hoy()
    lista_meses = _meses(hoy, meses)
    semanas = meses * 5
    resultado = []
    solicitudes = list(await db.scalars(select(SolicitudDemanda).where(SolicitudDemanda.estado_demanda.in_(EN_CARTERA))))
    for depto in DepartamentoProyecto:
        personas = list(await db.scalars(select(Usuario).where(
            Usuario.departamento == depto.value, Usuario.activo.is_(True), Usuario.tipo_recurso == TipoRecurso.INTERNO.value
        )))
        capacidad: dict[str, Decimal] = defaultdict(lambda: CERO)
        comprometido: dict[str, Decimal] = defaultdict(lambda: CERO)
        for p in await capacidad_service.calcular(db, personas, hoy, semanas):
            for s in p.semanas:
                capacidad[_mes(s.inicio)] += s.horas_disponibles
                comprometido[_mes(s.inicio)] += s.horas_asignadas
        demanda: dict[str, Decimal] = defaultdict(lambda: CERO)
        for s in solicitudes:
            if depto.value not in s.departamentos or not s.horas_estimadas:
                continue
            # Las horas son el total de la solicitud: cada departamento carga su parte igual.
            horas = s.horas_estimadas / len(s.departamentos)
            fin = _mes(s.fecha_deseada) if s.fecha_deseada and s.fecha_deseada >= hoy else None
            tramo = [m for m in lista_meses if fin is None or m <= fin] if fin else lista_meses[:3]
            tramo = tramo or lista_meses[:1]
            for m in tramo:
                demanda[m] += horas / len(tramo)
        resultado.append(CapacidadDepartamento(
            departamento=depto, personas=len(personas),
            meses=[MesCapacidad(mes=m, capacidad=Decimal(capacidad[m]).quantize(Decimal("0.1")),
                                comprometido=Decimal(comprometido[m]).quantize(Decimal("0.1")),
                                demanda=Decimal(demanda[m]).quantize(Decimal("0.1"))) for m in lista_meses],
        ))
    return resultado
