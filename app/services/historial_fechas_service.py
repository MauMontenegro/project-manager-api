"""Historial de la fecha tentativa y la comprometida de un proyecto, con su motivo.

Las fechas del proyecto no limitan las tareas: marcan desde dónde se cuenta el desfase. Por eso cada cambio queda
aquí: al crear el proyecto (sin fecha anterior), al editarlo (motivo obligatorio al mover una comprometida que ya
tenía valor) y al aprobarse un cambio que la mueve (con su solicitud y su descripción como motivo).
"""
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Actor
from app.models.control import CambioFechaProyecto
from app.models.proyecto import Proyecto
from app.schemas.proyecto import CambioFechaRead
from app.services import visibilidad

CAMPOS = ("fecha_tentativa", "fecha_comprometida")


def registrar(
    db: AsyncSession, actor: Actor | None, proyecto: Proyecto, campo: str, anterior: date | None, nueva: date | None,
    motivo: str | None, id_solicitud_cambio: int | None = None,
) -> None:
    """Agrega la entrada si la fecha cambió. No hace commit."""
    if anterior == nueva:
        return
    db.add(CambioFechaProyecto(
        id_proyecto=proyecto.id_proyecto, campo=campo, fecha_anterior=anterior, fecha_nueva=nueva,
        motivo=(motivo or "").strip() or None, id_actor=actor.id_usuario if actor else None,
        actor_nombre=actor.nombre if actor else "Sistema", id_solicitud_cambio=id_solicitud_cambio,
    ))


def registrar_iniciales(db: AsyncSession, actor: Actor, proyecto: Proyecto) -> None:
    """Las fechas con las que nace el proyecto (si trae alguna). No hace commit."""
    for campo in CAMPOS:
        registrar(db, actor, proyecto, campo, None, getattr(proyecto, campo), None)


async def listar(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[CambioFechaRead]:
    """Más reciente primero; en un conjunto, también las de sus subproyectos."""
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    filas = await db.execute(
        select(CambioFechaProyecto, Proyecto.nombre_proyecto)
        .join(Proyecto, Proyecto.id_proyecto == CambioFechaProyecto.id_proyecto)
        .where(or_(Proyecto.id_proyecto == id_proyecto, Proyecto.id_proyecto_padre == id_proyecto))
        .order_by(CambioFechaProyecto.fecha.desc(), CambioFechaProyecto.id_cambio_fecha.desc())
    )
    return [
        CambioFechaRead(**{c: getattr(f, c) for c in CambioFechaRead.model_fields if c != "nombre_proyecto"}, nombre_proyecto=nombre)
        for f, nombre in filas
    ]
