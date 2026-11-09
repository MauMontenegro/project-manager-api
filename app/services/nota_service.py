"""Notas de la PMO en un proyecto: contexto, acuerdos y pendientes que no son tareas.

- Cualquiera que vea el proyecto puede agregar notas (quedan a su nombre), también en proyectos cerrados.
- Solo su autor edita el texto. Fijar/desfijar y eliminar: el autor o quien gestiona el proyecto.
- Cada alta, edición y baja queda en la bitácora del proyecto con el texto anterior: la nota se puede corregir,
  pero su historia no se pierde.
"""
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.core.security import Actor, exigir
from app.models.proyecto import NotaProyecto, Proyecto
from app.schemas.historial import NotaIn, NotaUpdate
from app.services import auditoria_service, visibilidad

MSG_AUTOR = "Solo quien escribió la nota puede editar su texto"
MSG_GESTION = "Solo quien escribió la nota o quien gestiona el proyecto pueden hacerlo"


def _extracto(texto: str, largo: int = 80) -> str:
    plano = " ".join(texto.split())
    return plano if len(plano) <= largo else plano[: largo - 1] + "…"


async def _proyecto(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    return await db.get(Proyecto, id_proyecto)


async def _nota(db: AsyncSession, id_proyecto: int, id_nota: int) -> NotaProyecto:
    nota = await db.get(NotaProyecto, id_nota)
    if nota is None or nota.id_proyecto != id_proyecto:
        raise NotFoundError(f"La nota {id_nota} no existe en el proyecto {id_proyecto}")
    return nota


def _es_autor(actor: Actor, nota: NotaProyecto) -> bool:
    return actor.id_usuario is not None and actor.id_usuario == nota.id_autor


def _registrar(db: AsyncSession, actor: Actor, nota: NotaProyecto, accion: str, resumen: str, cambios: dict | None = None) -> None:
    auditoria_service.registrar(
        db, actor, entidad="nota", id_entidad=nota.id_nota, id_proyecto=nota.id_proyecto, accion=accion, resumen=resumen,
        cambios=cambios,
    )


async def listar(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[NotaProyecto]:
    """Fijadas primero; luego las más recientes."""
    await _proyecto(db, actor, id_proyecto)
    return list(await db.scalars(
        select(NotaProyecto).where(NotaProyecto.id_proyecto == id_proyecto)
        .order_by(NotaProyecto.fijada.desc(), NotaProyecto.fecha_creacion.desc(), NotaProyecto.id_nota.desc())
    ))


async def crear(db: AsyncSession, actor: Actor, id_proyecto: int, data: NotaIn) -> NotaProyecto:
    proyecto = await _proyecto(db, actor, id_proyecto)
    if data.fijada:
        exigir(actor.gestiona_proyecto(proyecto), "Solo quien gestiona el proyecto puede fijar notas al crearlas")
    nota = NotaProyecto(
        id_proyecto=id_proyecto, id_autor=actor.id_usuario, autor_nombre=actor.nombre, texto=data.texto.strip(),
        fijada=data.fijada,
    )
    db.add(nota)
    await db.flush()
    _registrar(db, actor, nota, "alta", f"Agregó la nota «{_extracto(nota.texto)}»", {"texto": [None, nota.texto]})
    await db.commit()
    await db.refresh(nota)
    return nota


async def actualizar(db: AsyncSession, actor: Actor, id_proyecto: int, id_nota: int, data: NotaUpdate) -> NotaProyecto:
    proyecto = await _proyecto(db, actor, id_proyecto)
    nota = await _nota(db, id_proyecto, id_nota)
    cambios = data.model_dump(exclude_unset=True, exclude_none=True)
    if "texto" in cambios:
        exigir(_es_autor(actor, nota), MSG_AUTOR)
        cambios["texto"] = cambios["texto"].strip()
    if "fijada" in cambios:
        exigir(_es_autor(actor, nota) or actor.gestiona_proyecto(proyecto), MSG_GESTION)
    diff = auditoria_service.diferencias({c: getattr(nota, c) for c in cambios}, cambios)
    if not diff:
        return nota
    for campo, valor in cambios.items():
        setattr(nota, campo, valor)
    if "texto" in diff:
        nota.fecha_edicion = datetime.now(UTC)
        _registrar(db, actor, nota, "edicion", f"Editó la nota «{_extracto(nota.texto)}»", {"texto": diff["texto"]})
    if "fijada" in diff:
        _registrar(db, actor, nota, "edicion", f"{'Fijó' if nota.fijada else 'Desfijó'} la nota «{_extracto(nota.texto)}»")
    await db.commit()
    await db.refresh(nota)
    return nota


async def eliminar(db: AsyncSession, actor: Actor, id_proyecto: int, id_nota: int) -> None:
    proyecto = await _proyecto(db, actor, id_proyecto)
    nota = await _nota(db, id_proyecto, id_nota)
    exigir(_es_autor(actor, nota) or actor.gestiona_proyecto(proyecto), MSG_GESTION)
    _registrar(
        db, actor, nota, "baja", f"Eliminó la nota de {nota.autor_nombre} «{_extracto(nota.texto)}»",
        {"texto": [nota.texto, None]},
    )
    await db.delete(nota)
    await db.commit()
