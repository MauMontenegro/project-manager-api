"""Catálogo de tipos de proyecto (Configuración): con él quien evalúa una solicitud la clasifica.
Lo editan el Administrador, el Director y los Gerentes. Un tipo en uso no se elimina."""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import Actor, exigir
from app.models.demanda import SolicitudDemanda, TipoProyecto
from app.schemas.control import TipoProyectoIn, TipoProyectoRead
from app.services import auditoria_service
from app.services.equipo_service import MSG_CATALOGO


async def listar(db: AsyncSession) -> list[TipoProyectoRead]:
    uso = (
        select(SolicitudDemanda.id_tipo_proyecto, func.count().label("n"))
        .where(SolicitudDemanda.id_tipo_proyecto.is_not(None)).group_by(SolicitudDemanda.id_tipo_proyecto).subquery()
    )
    filas = await db.execute(
        select(TipoProyecto, func.coalesce(uso.c.n, 0))
        .outerjoin(uso, uso.c.id_tipo_proyecto == TipoProyecto.id_tipo_proyecto).order_by(TipoProyecto.nombre)
    )
    return [TipoProyectoRead(id_tipo_proyecto=t.id_tipo_proyecto, nombre=t.nombre, solicitudes=n) for t, n in filas]


async def _sin_repetir(db: AsyncSession, nombre: str, id_tipo: int | None = None) -> None:
    q = select(TipoProyecto.id_tipo_proyecto).where(func.lower(TipoProyecto.nombre) == nombre.lower())
    if id_tipo is not None:
        q = q.where(TipoProyecto.id_tipo_proyecto != id_tipo)
    if await db.scalar(q):
        raise ConflictError(f"Ya existe el tipo de proyecto «{nombre}»")


async def _obtener(db: AsyncSession, id_tipo: int) -> TipoProyecto:
    tipo = await db.get(TipoProyecto, id_tipo)
    if tipo is None:
        raise NotFoundError(f"Tipo de proyecto con id {id_tipo} no existe")
    return tipo


async def crear(db: AsyncSession, actor: Actor, data: TipoProyectoIn) -> TipoProyectoRead:
    exigir(actor.gestiona_equipo, MSG_CATALOGO)
    await _sin_repetir(db, data.nombre)
    tipo = TipoProyecto(nombre=data.nombre)
    db.add(tipo)
    await db.flush()
    auditoria_service.registrar(db, actor, entidad="tipo_proyecto", id_entidad=tipo.id_tipo_proyecto, accion="alta", resumen=f"Tipo de proyecto «{tipo.nombre}» creado")
    await db.commit()
    return TipoProyectoRead(id_tipo_proyecto=tipo.id_tipo_proyecto, nombre=tipo.nombre)


async def renombrar(db: AsyncSession, actor: Actor, id_tipo: int, data: TipoProyectoIn) -> TipoProyectoRead:
    """Las solicitudes que lo usan toman el nombre nuevo."""
    exigir(actor.gestiona_equipo, MSG_CATALOGO)
    tipo = await _obtener(db, id_tipo)
    await _sin_repetir(db, data.nombre, id_tipo)
    anterior, tipo.nombre = tipo.nombre, data.nombre
    auditoria_service.registrar(db, actor, entidad="tipo_proyecto", id_entidad=id_tipo, accion="edicion", resumen=f"Tipo de proyecto «{anterior}» renombrado a «{tipo.nombre}»")
    await db.commit()
    return next(t for t in await listar(db) if t.id_tipo_proyecto == id_tipo)


async def eliminar(db: AsyncSession, actor: Actor, id_tipo: int) -> None:
    exigir(actor.gestiona_equipo, MSG_CATALOGO)
    tipo = await _obtener(db, id_tipo)
    en_uso = await db.scalar(select(func.count()).select_from(SolicitudDemanda).where(SolicitudDemanda.id_tipo_proyecto == id_tipo))
    if en_uso:
        raise ConflictError(f"No se puede eliminar «{tipo.nombre}»: lo tienen {en_uso} solicitud(es). Renómbralo o cámbiales el tipo primero.")
    auditoria_service.registrar(db, actor, entidad="tipo_proyecto", id_entidad=id_tipo, accion="baja", resumen=f"Tipo de proyecto «{tipo.nombre}» eliminado")
    await db.delete(tipo)
    await db.commit()
