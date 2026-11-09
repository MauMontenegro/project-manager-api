"""Hitos y entregables de un proyecto, de sus etapas o de sus tareas.

Ciclo: `Pendiente` → `Entregado` (la persona de la tarea o quien gestiona el proyecto, con evidencia) → `Aprobado` o
`Rechazado` por el Product Owner. Si el Product Owner es externo (sin cuenta), quien gestiona registra su decisión.
Un rechazado se vuelve a entregar; quien gestiona puede reabrir cualquiera (`Pendiente`). El atraso no es un estado:
se calcula con la fecha comprometida. En un conjunto, la lista incluye los de sus subproyectos (solo se gestionan en
el suyo)."""
from datetime import UTC, date, datetime

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.enums import EstadoHito, EstadoProyecto, TipoHito
from app.models.operacion import EtapaProyecto, HitoEntregable, Tarea
from app.models.proyecto import Proyecto
from app.schemas.hito import HitoCreate, HitoEstadoIn, HitoRead, HitoUpdate
from app.services import auditoria_service, contrato_service

MSG_GESTION = "Solo el líder del proyecto, el Gerente de su departamento o el Administrador pueden gestionar sus hitos"
ABIERTOS = (EstadoHito.PENDIENTE.value, EstadoHito.RECHAZADO.value)


def _leer(h: HitoEntregable, hoy: date) -> HitoRead:
    t = h.tarea
    e = t.etapa if t else h.etapa
    return HitoRead(
        id_hito=h.id_hito, id_proyecto=h.id_proyecto, departamento=h.proyecto.departamento, tipo=h.tipo,
        nombre_entregable=h.nombre_entregable, descripcion=h.descripcion,
        id_etapa=e.id_etapa if e else None, nombre_etapa=e.nombre_etapa if e else None, orden_etapa=e.orden_secuencia if e else None,
        id_tarea=h.id_tarea, titulo_tarea=t.titulo if t else None, id_responsable=t.id_usuario if t else None,
        fecha_comprometida=h.fecha_comprometida, fecha_entrega_real=h.fecha_entrega_real, url_evidencia=h.url_evidencia,
        estado_hito=h.estado_hito,
        atrasado=h.estado_hito in ABIERTOS and h.fecha_comprometida is not None and h.fecha_comprometida < hoy,
        comentario_revision=h.comentario_revision, fecha_revision=h.fecha_revision, revisado_por_nombre=h.revisado_por_nombre,
        fecha_creacion=h.fecha_creacion,
    )


def _consulta():
    return select(HitoEntregable).options(
        selectinload(HitoEntregable.proyecto), selectinload(HitoEntregable.etapa),
        selectinload(HitoEntregable.tarea).selectinload(Tarea.etapa),
    )


async def _obtener(db: AsyncSession, id_proyecto: int, id_hito: int) -> HitoEntregable:
    hito = await db.scalar(_consulta().where(HitoEntregable.id_hito == id_hito).execution_options(populate_existing=True))
    if hito is None or hito.id_proyecto != id_proyecto:
        raise NotFoundError(f"El hito {id_hito} no existe en el proyecto {id_proyecto}")
    return hito


async def _proyecto(db: AsyncSession, id_proyecto: int) -> Proyecto:
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    return proyecto


def _abierto(proyecto: Proyecto) -> None:
    if EstadoProyecto(proyecto.estado_proyecto) in ESTADOS_FINALES:
        raise BusinessRuleError(f"El proyecto está '{proyecto.estado_proyecto}': sus hitos ya no admiten cambios")


def _auditar(db: AsyncSession, actor: Actor, hito: HitoEntregable, accion: str, resumen: str, cambios: dict | None = None) -> None:
    auditoria_service.registrar(
        db, actor, entidad="hito", id_entidad=hito.id_hito, id_proyecto=hito.id_proyecto, accion=accion, resumen=resumen,
        cambios=cambios,
    )


def _exigir_fecha(hito: HitoEntregable) -> None:
    if hito.tipo == TipoHito.HITO.value and hito.fecha_comprometida is None:
        raise BusinessRuleError("Un hito es un punto de control: indica su fecha comprometida")


async def listar(db: AsyncSession, id_proyecto: int, *, id_tarea: int | None = None) -> list[HitoRead]:
    """Ordenados por fecha comprometida (sin fecha al final)."""
    proyecto = await _proyecto(db, id_proyecto)
    ids = [id_proyecto]
    if proyecto.es_conjunto:
        ids += list(await db.scalars(select(Proyecto.id_proyecto).where(Proyecto.id_proyecto_padre == id_proyecto)))
    stmt = _consulta().where(HitoEntregable.id_proyecto.in_(ids))
    if id_tarea is not None:
        stmt = stmt.where(HitoEntregable.id_tarea == id_tarea)
    hitos = await db.scalars(stmt.order_by(HitoEntregable.fecha_comprometida.asc().nulls_last(), HitoEntregable.id_hito))
    hoy = date.today()
    return [_leer(h, hoy) for h in hitos]


async def conteo_por_tarea(db: AsyncSession, ids_tareas: list[int]) -> dict[int, tuple[int, int]]:
    """Por tarea: (hitos, aprobados)."""
    if not ids_tareas:
        return {}
    filas = await db.execute(
        select(
            HitoEntregable.id_tarea, func.count(),
            func.count(case((HitoEntregable.estado_hito == EstadoHito.APROBADO.value, 1))),
        ).where(HitoEntregable.id_tarea.in_(ids_tareas)).group_by(HitoEntregable.id_tarea)
    )
    return {t: (n, a) for t, n, a in filas}


async def crear(db: AsyncSession, actor: Actor, id_proyecto: int, data: HitoCreate) -> HitoRead:
    proyecto = await _proyecto(db, id_proyecto)
    exigir(actor.gestiona_proyecto(proyecto), MSG_GESTION)
    _abierto(proyecto)
    hito = HitoEntregable(id_proyecto=id_proyecto, **data.model_dump())
    if data.id_tarea is not None:
        tarea = await db.get(Tarea, data.id_tarea)
        if tarea is None or tarea.id_proyecto != id_proyecto:
            raise NotFoundError(f"La tarea {data.id_tarea} no existe en el proyecto {id_proyecto}")
        hito.fecha_comprometida = data.fecha_comprometida or tarea.fecha_fin
    elif data.id_etapa is not None:
        etapa = await db.get(EtapaProyecto, data.id_etapa)
        if etapa is None or etapa.id_proyecto != id_proyecto:
            raise NotFoundError(f"La etapa {data.id_etapa} no existe en el proyecto {id_proyecto}")
        hito.fecha_comprometida = data.fecha_comprometida or etapa.fecha_fin_est
    _exigir_fecha(hito)
    db.add(hito)
    await db.flush()
    _auditar(db, actor, hito, "alta", f"Creó el entregable «{hito.nombre_entregable}» ({hito.tipo})")
    await db.commit()
    return _leer(await _obtener(db, id_proyecto, hito.id_hito), date.today())


async def actualizar(db: AsyncSession, actor: Actor, id_proyecto: int, id_hito: int, data: HitoUpdate) -> HitoRead:
    proyecto = await _proyecto(db, id_proyecto)
    exigir(actor.gestiona_proyecto(proyecto), MSG_GESTION)
    _abierto(proyecto)
    hito = await _obtener(db, id_proyecto, id_hito)
    cambios = data.model_dump(exclude_unset=True)
    for campo in ("tipo", "nombre_entregable"):
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")
    antes = {c: getattr(hito, c) for c in cambios}
    for campo, valor in cambios.items():
        setattr(hito, campo, valor)
    _exigir_fecha(hito)
    diff = auditoria_service.diferencias(antes, {c: getattr(hito, c) for c in cambios})
    if diff:
        _auditar(db, actor, hito, "edicion", f"Editó el entregable «{hito.nombre_entregable}»: {', '.join(diff)}", diff)
    await db.commit()
    return _leer(await _obtener(db, id_proyecto, id_hito), date.today())


async def eliminar(db: AsyncSession, actor: Actor, id_proyecto: int, id_hito: int) -> None:
    proyecto = await _proyecto(db, id_proyecto)
    exigir(actor.gestiona_proyecto(proyecto), MSG_GESTION)
    _abierto(proyecto)
    hito = await _obtener(db, id_proyecto, id_hito)
    await contrato_service.exigir_hitos_sin_pagos(db, [hito.id_hito])
    _auditar(db, actor, hito, "baja", f"Eliminó el entregable «{hito.nombre_entregable}»")
    await db.delete(hito)
    await db.commit()


async def cambiar_estado(db: AsyncSession, actor: Actor, id_proyecto: int, id_hito: int, data: HitoEstadoIn) -> HitoRead:
    proyecto = await _proyecto(db, id_proyecto)
    _abierto(proyecto)
    hito = await _obtener(db, id_proyecto, id_hito)
    gestiona = actor.gestiona_proyecto(proyecto)
    yo = actor.id_usuario
    actual, nuevo = EstadoHito(hito.estado_hito), data.estado

    if nuevo == EstadoHito.ENTREGADO:
        exigir(gestiona or (yo is not None and hito.tarea is not None and hito.tarea.id_usuario == yo),
               "Solo la persona de la tarea o quien gestiona el proyecto pueden entregarlo")
        if actual not in (EstadoHito.PENDIENTE, EstadoHito.RECHAZADO):
            raise BusinessRuleError(f"Ya está '{actual.value}'")
        hito.fecha_entrega_real = data.fecha_entrega_real or date.today()
        if data.url_evidencia is not None:
            hito.url_evidencia = data.url_evidencia.strip() or None
    elif nuevo in (EstadoHito.APROBADO, EstadoHito.RECHAZADO):
        es_po = yo is not None and proyecto.product_owner_id == yo
        exigir(es_po or gestiona, "Solo el Product Owner (o quien gestiona el proyecto, en su nombre) puede revisarlo")
        if actual != EstadoHito.ENTREGADO:
            raise BusinessRuleError("Solo se revisa lo que ya se entregó")
        comentario = (data.comentario or "").strip() or None
        if nuevo == EstadoHito.RECHAZADO and comentario is None:
            raise BusinessRuleError("Indica por qué se rechaza para que se pueda corregir")
        hito.comentario_revision = comentario
        hito.fecha_revision = datetime.now(UTC)
        hito.id_revisado_por, hito.revisado_por_nombre = yo, actor.nombre
    else:  # reabrir
        exigir(gestiona, MSG_GESTION)
        hito.fecha_entrega_real = None
        hito.comentario_revision = hito.fecha_revision = hito.id_revisado_por = hito.revisado_por_nombre = None

    _auditar(
        db, actor, hito, "estado",
        f"Entregable «{hito.nombre_entregable}»: {actual.value} → {nuevo.value}"
        + (f" · {data.comentario.strip()}" if data.comentario and data.comentario.strip() else ""),
        {"estado_hito": [actual.value, nuevo.value]},
    )
    hito.estado_hito = nuevo.value
    await contrato_service._recalcular_costo(db, proyecto)  # un entregable aprobado devenga su pago
    await db.commit()
    return _leer(await _obtener(db, id_proyecto, id_hito), date.today())

