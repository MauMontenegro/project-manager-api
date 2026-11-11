"""Demanda (solicitudes de proyecto) y portafolio.

- Cualquiera registra una solicitud (queda como solicitante). Ve las suyas; Gerentes, Director y Administrador ven
  todas y reciben un aviso en la campana, que se cierra para todos al resolverla.
- El solicitante la edita o la retira (`Retirada`, no se borra) mientras está `Solicitado`; los evaluadores la
  analizan: criterios, horas, departamento y estado. Cualquiera de ellos la aprueba creando el proyecto con
  `id_solicitud` (pasa a `En Ejecución`) solo con el análisis completo, o la rechaza con un motivo en sus notas.
  El solicitante recibe un aviso en la campana en ambos casos.
- Puntaje (0–100) = 35 % valor de negocio + 25 % urgencia + 20 % riesgo de no hacerlo + 20 % alineación estratégica,
  cada criterio de 1 a 5. Nulo si falta alguno.
- Demanda vs. capacidad por departamento y mes: capacidad planificable de su gente (sin ausencias), horas ya
  comprometidas en tareas abiertas y horas de solicitudes priorizadas, esperando capacidad o planeadas (repartidas
  de este mes a su fecha deseada, o en tres meses si no tiene).
"""
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.demanda import AvisoSolicitud, SolicitudDemanda
from app.models.enums import DepartamentoProyecto, EstadoDemanda, RolSistema, TipoAvisoSolicitud, TipoRecurso
from app.models.organizacion import Area, Empresa, Usuario
from app.models.proyecto import Proyecto
from app.schemas.control import CapacidadDepartamento, MesCapacidad, SolicitudIn, SolicitudRead, SolicitudUpdate
from app.services import auditoria_service, calendario, capacidad_service, configuracion_service

PESOS = {"valor_negocio": Decimal("0.35"), "urgencia": Decimal("0.25"), "riesgo_no_hacer": Decimal("0.20"), "alineacion_estrategica": Decimal("0.20")}
CAMPOS_ANALISIS = {"departamento", "valor_negocio", "urgencia", "riesgo_no_hacer", "alineacion_estrategica", "notas_analisis", "estado_demanda"}
EN_CARTERA = (EstadoDemanda.PRIORIZADO.value, EstadoDemanda.ESPERANDO_CAPACIDAD.value, EstadoDemanda.PLANEADO.value)
RESUELTAS = (EstadoDemanda.EN_EJECUCION.value, EstadoDemanda.RECHAZADO.value, EstadoDemanda.RETIRADA.value)
CERO = Decimal("0.0")


def puntaje(s: SolicitudDemanda) -> Decimal | None:
    valores = {c: getattr(s, c) for c in PESOS}
    if any(v is None for v in valores.values()):
        return None
    return sum((PESOS[c] * Decimal(v - 1) / 4 * 100 for c, v in valores.items()), Decimal(0)).quantize(Decimal("0.1"))


def admite_adjuntos(actor: Actor, s: SolicitudDemanda) -> bool:
    """Subir adjuntos: el solicitante mientras puede editarla; los evaluadores mientras no se resuelve."""
    if s.estado_demanda in RESUELTAS:
        return False
    return actor.gestiona_equipo or (s.id_usuario_solicitante == actor.id_usuario and s.estado_demanda == EstadoDemanda.SOLICITADO.value)


def faltantes_analisis(s: SolicitudDemanda) -> list[str]:
    """Lo que falta para poder aprobarla: con esto se compara contra el portafolio y la capacidad."""
    faltan = [] if s.departamento else ["departamento DTI"]
    if s.horas_estimadas is None:
        faltan.append("horas estimadas")
    if puntaje(s) is None:
        faltan.append("los cuatro criterios de priorización")
    return faltan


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
        salida.append(SolicitudRead(
            **{c: getattr(s, c) for c in SolicitudRead.model_fields if c not in _CALCULADOS},
            puntaje=puntaje(s), faltantes_analisis=faltantes_analisis(s) if abierta else [],
            departamento_solicitante=deptos.get(s.id_usuario_solicitante),
            dias_espera=calendario.dias_habiles_entre(config, calendario.fecha_local(s.fecha_solicitud), hoy) if abierta else None,
            id_proyecto=p.id_proyecto if p else None, estado_proyecto=p.estado_proyecto if p else None,
            avance_proyecto=p.porcentaje_avance if p else None,
        ))
    return salida


async def leer(db: AsyncSession, s: SolicitudDemanda) -> SolicitudRead:
    return (await _leer(db, [s]))[0]


async def listar(db: AsyncSession, actor: Actor) -> list[SolicitudRead]:
    stmt = select(SolicitudDemanda)
    if not actor.gestiona_equipo:
        stmt = stmt.where(SolicitudDemanda.id_usuario_solicitante == actor.id_usuario)
    leidas = await _leer(db, list(await db.scalars(stmt)))
    return sorted(leidas, key=lambda s: (s.puntaje is None, -(s.puntaje or 0), s.fecha_solicitud))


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


async def avisar_solicitante(db: AsyncSession, s: SolicitudDemanda, tipo: TipoAvisoSolicitud) -> None:
    """Le dice a quien la registró cómo se resolvió. Si ya tenía ese aviso (se reabrió y se resolvió igual), vuelve a
    quedar sin leer con la fecha de ahora. No hace commit."""
    aviso = await db.scalar(select(AvisoSolicitud).where(
        AvisoSolicitud.id_solicitud == s.id_solicitud, AvisoSolicitud.id_usuario == s.id_usuario_solicitante,
        AvisoSolicitud.tipo == tipo.value,
    ))
    if aviso is None:
        db.add(AvisoSolicitud(id_solicitud=s.id_solicitud, id_usuario=s.id_usuario_solicitante, tipo=tipo.value))
    else:
        aviso.leida, aviso.fecha_leida, aviso.fecha = False, None, datetime.now(UTC)


async def crear(db: AsyncSession, actor: Actor, data: SolicitudIn) -> SolicitudRead:
    if actor.id_usuario is None:
        raise BusinessRuleError("Solo una persona del sistema registra solicitudes")
    await _validar_area(db, data.id_empresa, data.id_area)
    valores = data.model_dump()
    if not actor.gestiona_equipo:
        for c in CAMPOS_ANALISIS - {"estado_demanda"}:
            if c != "departamento":
                valores[c] = None
    s = SolicitudDemanda(
        id_usuario_solicitante=actor.id_usuario, estado_demanda=EstadoDemanda.SOLICITADO.value,
        **{k: (v.value if hasattr(v, "value") else v) for k, v in valores.items()},
    )
    db.add(s)
    await db.flush()
    await _avisar_evaluadores(db, s)
    auditoria_service.registrar(db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="alta", resumen=f"Solicitud «{data.titulo}»")
    await db.commit()
    await db.refresh(s)
    return await leer(db, s)


async def obtener(db: AsyncSession, actor: Actor, id_solicitud: int) -> SolicitudDemanda:
    """La solicitud si quien consulta la puede ver (la registró o la evalúa); si no, `404`."""
    s = await db.get(SolicitudDemanda, id_solicitud)
    if s is None or not (actor.gestiona_equipo or s.id_usuario_solicitante == actor.id_usuario):
        raise NotFoundError(f"Solicitud con id {id_solicitud} no existe")
    return s


async def actualizar(db: AsyncSession, actor: Actor, id_solicitud: int, data: SolicitudUpdate) -> SolicitudRead:
    s = await obtener(db, actor, id_solicitud)
    cambios = data.model_dump(exclude_unset=True)
    if not actor.gestiona_equipo:
        exigir(s.estado_demanda == EstadoDemanda.SOLICITADO.value, "La solicitud ya está en análisis: solo la edita el Gerente")
        exigir(not (CAMPOS_ANALISIS - {"departamento"}) & cambios.keys(), "Solo el Gerente o el Administrador analizan y priorizan")
    if s.estado_demanda == EstadoDemanda.RETIRADA.value:
        raise BusinessRuleError("La solicitud fue retirada por quien la registró")
    if s.estado_demanda == EstadoDemanda.EN_EJECUCION.value and "estado_demanda" in cambios:
        raise BusinessRuleError("La solicitud ya es un proyecto")
    for campo in ("titulo", "descripcion_necesidad", "id_empresa", "id_area"):
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")
    if {"id_empresa", "id_area"} & cambios.keys():
        await _validar_area(db, cambios.get("id_empresa", s.id_empresa), cambios.get("id_area", s.id_area))
    rechaza = cambios.get("estado_demanda") == EstadoDemanda.RECHAZADO and s.estado_demanda != EstadoDemanda.RECHAZADO.value
    if rechaza:
        if not (cambios.get("notas_analisis", s.notas_analisis) or "").strip():
            raise BusinessRuleError("Indica el motivo del rechazo en las notas del análisis")
        await cerrar_avisos(db, s.id_solicitud)
        await avisar_solicitante(db, s, TipoAvisoSolicitud.RECHAZADA)
    for campo, valor in cambios.items():
        setattr(s, campo, valor.value if hasattr(valor, "value") else valor)
    if rechaza:
        auditoria_service.registrar(
            db, actor, entidad="solicitud", id_entidad=s.id_solicitud, accion="edicion",
            resumen=f"Rechazó la solicitud «{s.titulo}»: {s.notas_analisis}",
        )
    await db.commit()
    return await leer(db, s)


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
            if s.departamento != depto.value or not s.horas_estimadas:
                continue
            fin = _mes(s.fecha_deseada) if s.fecha_deseada and s.fecha_deseada >= hoy else None
            tramo = [m for m in lista_meses if fin is None or m <= fin] if fin else lista_meses[:3]
            tramo = tramo or lista_meses[:1]
            for m in tramo:
                demanda[m] += s.horas_estimadas / len(tramo)
        resultado.append(CapacidadDepartamento(
            departamento=depto, personas=len(personas),
            meses=[MesCapacidad(mes=m, capacidad=Decimal(capacidad[m]).quantize(Decimal("0.1")),
                                comprometido=Decimal(comprometido[m]).quantize(Decimal("0.1")),
                                demanda=Decimal(demanda[m]).quantize(Decimal("0.1"))) for m in lista_meses],
        ))
    return resultado
