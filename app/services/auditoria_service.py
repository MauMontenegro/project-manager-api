"""Bitácora de cambios. Las entradas se agregan a la sesión de la operación auditada,
así se confirman (o se descartan) en la misma transacción."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Actor
from app.models.equipo import Bitacora
from app.models.operacion import Tarea
from app.models.proyecto import Proyecto
from app.schemas.historial import BitacoraProyectoRead
from app.services import calendario


def _json(valor: Any) -> Any:
    if isinstance(valor, Decimal):
        return format(valor.normalize(), "f")
    if isinstance(valor, date):
        return valor.isoformat()
    return valor


def diferencias(antes: dict[str, Any], despues: dict[str, Any]) -> dict[str, list[Any]]:
    """{campo: [antes, después]} solo para los campos que cambiaron."""
    return {
        campo: [_json(antes.get(campo)), _json(valor)]
        for campo, valor in despues.items()
        if _json(antes.get(campo)) != _json(valor)
    }


def registrar(
    db: AsyncSession,
    actor: Actor,
    *,
    entidad: str,
    id_entidad: int,
    accion: str,
    resumen: str,
    id_proyecto: int | None = None,
    id_usuario_afectado: int | None = None,
    cambios: dict[str, Any] | None = None,
) -> None:
    """`id_proyecto` liga la entrada al historial del proyecto; para `entidad="proyecto"` es el mismo `id_entidad`."""
    if entidad == "proyecto" and id_proyecto is None:
        id_proyecto = id_entidad
    db.add(
        Bitacora(
            id_actor=actor.id_usuario,
            actor_nombre=actor.nombre,
            entidad=entidad,
            id_entidad=id_entidad,
            id_proyecto=id_proyecto,
            id_usuario_afectado=id_usuario_afectado,
            accion=accion,
            resumen=resumen,
            cambios=cambios or None,
        )
    )


async def listar(
    db: AsyncSession, *, id_usuario_afectado: int | None = None, entidad: str | None = None, limit: int = 50
) -> list[Bitacora]:
    stmt = select(Bitacora).order_by(Bitacora.fecha.desc(), Bitacora.id_bitacora.desc()).limit(limit)
    if id_usuario_afectado is not None:
        stmt = stmt.where(Bitacora.id_usuario_afectado == id_usuario_afectado)
    if entidad is not None:
        stmt = stmt.where(Bitacora.entidad == entidad)
    return list(await db.scalars(stmt))


def _inicio(dia: date) -> datetime:
    return datetime.combine(dia, time.min, tzinfo=calendario.zona())


async def _ids_proyecto(db: AsyncSession, id_proyecto: int) -> list[int]:
    """El proyecto y, si es un conjunto, sus subproyectos (su historial incluye el de ellos)."""
    return [id_proyecto, *await db.scalars(select(Proyecto.id_proyecto).where(Proyecto.id_proyecto_padre == id_proyecto))]


async def historial_proyecto(
    db: AsyncSession, id_proyecto: int, *, entidad: str | None = None, id_actor: int | None = None,
    desde: date | None = None, hasta: date | None = None, buscar: str | None = None, limit: int = 50, offset: int = 0,
) -> tuple[list[BitacoraProyectoRead], int]:
    """Todo lo registrado del proyecto (y de sus tareas, hitos, asignaciones, notas…), lo más reciente primero.
    `desde`/`hasta` son fechas locales, inclusivas."""
    filtros = [Bitacora.id_proyecto.in_(await _ids_proyecto(db, id_proyecto))]
    if entidad is not None:
        filtros.append(Bitacora.entidad == entidad)
    if id_actor is not None:
        filtros.append(Bitacora.id_actor == id_actor)
    if desde is not None:
        filtros.append(Bitacora.fecha >= _inicio(desde))
    if hasta is not None:
        filtros.append(Bitacora.fecha < _inicio(hasta + timedelta(days=1)))
    if buscar:
        patron = "%" + buscar.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        filtros.append(Bitacora.resumen.ilike(patron, escape="\\"))

    total = await db.scalar(select(func.count()).select_from(Bitacora).where(*filtros))
    filas = await db.execute(
        select(Bitacora, Tarea.titulo, Proyecto.nombre_proyecto, Proyecto.departamento)
        .outerjoin(Tarea, and_(Bitacora.entidad == "tarea", Tarea.id_tarea == Bitacora.id_entidad))
        .outerjoin(Proyecto, Proyecto.id_proyecto == Bitacora.id_proyecto)
        .where(*filtros)
        .order_by(Bitacora.fecha.desc(), Bitacora.id_bitacora.desc())
        .limit(limit).offset(offset)
    )
    return [
        BitacoraProyectoRead.model_validate(b).model_copy(update={
            "titulo_tarea": titulo, "nombre_proyecto": nombre, "departamento": depto,
        })
        for b, titulo, nombre, depto in filas
    ], total or 0
