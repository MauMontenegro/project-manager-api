"""Demanda (solicitudes de proyecto) y portafolio.

- Cualquiera registra una solicitud (queda como solicitante). Ve las suyas; Gerente y Administrador ven todas y
  reciben un aviso en la campana, que se cierra para todos al resolverla (aprobada o rechazada).
- El solicitante la edita mientras está `Solicitado`; Gerente y Administrador la analizan: criterios, estado y
  departamento. Cualquier Gerente o el Administrador la aprueba creando el proyecto con `id_solicitud` (pasa a
  `En Ejecución`), o la rechaza con un motivo en sus notas.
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

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import Actor, exigir
from app.models.demanda import AvisoSolicitud, SolicitudDemanda
from app.models.enums import DepartamentoProyecto, EstadoDemanda, RolSistema, TipoRecurso
from app.models.organizacion import Area, Empresa, Usuario
from app.models.proyecto import Proyecto
from app.schemas.control import CapacidadDepartamento, MesCapacidad, SolicitudIn, SolicitudRead, SolicitudUpdate
from app.services import auditoria_service, calendario, capacidad_service

PESOS = {"valor_negocio": Decimal("0.35"), "urgencia": Decimal("0.25"), "riesgo_no_hacer": Decimal("0.20"), "alineacion_estrategica": Decimal("0.20")}
CAMPOS_ANALISIS = {"departamento", "valor_negocio", "urgencia", "riesgo_no_hacer", "alineacion_estrategica", "notas_analisis", "estado_demanda"}
EN_CARTERA = (EstadoDemanda.PRIORIZADO.value, EstadoDemanda.ESPERANDO_CAPACIDAD.value, EstadoDemanda.PLANEADO.value)
CERO = Decimal("0.0")


def puntaje(s: SolicitudDemanda) -> Decimal | None:
    valores = {c: getattr(s, c) for c in PESOS}
    if any(v is None for v in valores.values()):
        return None
    return sum((PESOS[c] * Decimal(v - 1) / 4 * 100 for c, v in valores.items()), Decimal(0)).quantize(Decimal("0.1"))


def _leer(s: SolicitudDemanda, id_proyecto: int | None) -> SolicitudRead:
    datos = {c: getattr(s, c) for c in SolicitudRead.model_fields if c not in ("puntaje", "id_proyecto")}
    return SolicitudRead(**datos, puntaje=puntaje(s), id_proyecto=id_proyecto)


async def _proyectos_de(db: AsyncSession, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    return dict((await db.execute(select(Proyecto.id_solicitud, Proyecto.id_proyecto).where(Proyecto.id_solicitud.in_(ids)))).all())


async def listar(db: AsyncSession, actor: Actor) -> list[SolicitudRead]:
    stmt = select(SolicitudDemanda)
    if not actor.gestiona_equipo:
        stmt = stmt.where(SolicitudDemanda.id_usuario_solicitante == actor.id_usuario)
    filas = list(await db.scalars(stmt))
    proyectos = await _proyectos_de(db, [s.id_solicitud for s in filas])
    leidas = [_leer(s, proyectos.get(s.id_solicitud)) for s in filas]
    return sorted(leidas, key=lambda s: (s.puntaje is None, -(s.puntaje or 0), s.fecha_solicitud))


async def _validar_area(db: AsyncSession, id_empresa: int, id_area: int) -> None:
    if await db.get(Empresa, id_empresa) is None:
        raise NotFoundError(f"Empresa con id {id_empresa} no existe")
    area = await db.get(Area, id_area)
    if area is None or area.id_empresa != id_empresa:
        raise BusinessRuleError("El área no pertenece a la empresa")


async def _avisar_evaluadores(db: AsyncSession, s: SolicitudDemanda) -> None:
    """Un aviso por cada Gerente y Administrador activo, aunque sea quien la registró."""
    evaluadores = await db.scalars(
        select(Usuario.id_usuario).where(
            Usuario.activo.is_(True),
            Usuario.rol.in_((RolSistema.ADMINISTRADOR.value, RolSistema.GERENTE.value)),
        )
    )
    db.add_all(AvisoSolicitud(id_solicitud=s.id_solicitud, id_usuario=u) for u in evaluadores)


async def cerrar_avisos(db: AsyncSession, id_solicitud: int) -> None:
    """Resuelta la solicitud, ya no hay nada que evaluar: sus avisos pendientes quedan leídos. No hace commit."""
    await db.execute(
        update(AvisoSolicitud)
        .where(AvisoSolicitud.id_solicitud == id_solicitud, AvisoSolicitud.leida.is_(False))
        .values(leida=True, fecha_leida=datetime.now(UTC))
    )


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
    return _leer(s, None)


async def _solicitud(db: AsyncSession, actor: Actor, id_solicitud: int) -> SolicitudDemanda:
    s = await db.get(SolicitudDemanda, id_solicitud)
    if s is None or not (actor.gestiona_equipo or s.id_usuario_solicitante == actor.id_usuario):
        raise NotFoundError(f"Solicitud con id {id_solicitud} no existe")
    return s


async def actualizar(db: AsyncSession, actor: Actor, id_solicitud: int, data: SolicitudUpdate) -> SolicitudRead:
    s = await _solicitud(db, actor, id_solicitud)
    cambios = data.model_dump(exclude_unset=True)
    if not actor.gestiona_equipo:
        exigir(s.estado_demanda == EstadoDemanda.SOLICITADO.value, "La solicitud ya está en análisis: solo la edita el Gerente")
        exigir(not (CAMPOS_ANALISIS - {"departamento"}) & cambios.keys(), "Solo el Gerente o el Administrador analizan y priorizan")
    if s.estado_demanda == EstadoDemanda.EN_EJECUCION.value and "estado_demanda" in cambios:
        raise BusinessRuleError("La solicitud ya es un proyecto")
    for campo in ("titulo", "descripcion_necesidad", "id_empresa", "id_area"):
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")
    if {"id_empresa", "id_area"} & cambios.keys():
        await _validar_area(db, cambios.get("id_empresa", s.id_empresa), cambios.get("id_area", s.id_area))
    if cambios.get("estado_demanda") == EstadoDemanda.RECHAZADO:
        if not (cambios.get("notas_analisis", s.notas_analisis) or "").strip():
            raise BusinessRuleError("Indica el motivo del rechazo en las notas del análisis")
        await cerrar_avisos(db, s.id_solicitud)
    for campo, valor in cambios.items():
        setattr(s, campo, valor.value if hasattr(valor, "value") else valor)
    await db.commit()
    return _leer(s, (await _proyectos_de(db, [s.id_solicitud])).get(s.id_solicitud))


async def eliminar(db: AsyncSession, actor: Actor, id_solicitud: int) -> None:
    s = await _solicitud(db, actor, id_solicitud)
    exigir(actor.gestiona_equipo or s.estado_demanda == EstadoDemanda.SOLICITADO.value, "La solicitud ya está en análisis")
    if await _proyectos_de(db, [id_solicitud]):
        raise ConflictError("La solicitud ya se convirtió en proyecto")
    await db.delete(s)
    await db.commit()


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
