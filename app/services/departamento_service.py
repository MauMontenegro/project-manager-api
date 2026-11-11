"""Configuración de cada departamento: plantillas de proyecto (sus fases) y catálogo de etiquetas.
La edita el Gerente del departamento o el Administrador.

Plantillas: cada ámbito (un departamento, o «General» para el proyecto conjunto) tiene varias; una es la base (se usa si al crear el proyecto no se elige otra). Se crea
con etapas propias o copiando las de otra. La base no se elimina (antes se marca otra como base). Los proyectos copian
las etapas al crearse, así que editar o borrar una plantilla no afecta a los existentes. Las de «General» las
administra cualquier Gerente o el Administrador (quienes crean conjuntos).
"""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import FASES_CONJUNTO, MACRO_ETAPAS, estados_etapa
from app.models.departamento import Etiqueta, PlantillaEtapa, PlantillaProyecto
from app.models.enums import AmbitoPlantilla, DepartamentoProyecto
from app.models.proyecto import Proyecto
from app.schemas.departamento import (
    EtiquetaIn, PlantillaEtapaIn, PlantillaEtapasIn, PlantillaProyectoIn, PlantillaProyectoRead, PlantillaProyectoUpdate,
)


def exigir_gestion(actor: Actor, departamento: str) -> None:
    if departamento == AmbitoPlantilla.GENERAL.value:
        exigir(actor.gestiona_equipo, "Solo los Gerentes o el Administrador pueden modificar las plantillas generales")
        return
    exigir(
        actor.alcance_total or (actor.gestiona_equipo and actor.departamento == departamento),
        f"Solo el Gerente de {departamento} o el Administrador pueden modificar su configuración",
    )


# ---------- Plantillas de proyecto ----------
def _consulta():
    return select(PlantillaProyecto).options(selectinload(PlantillaProyecto.etapas)).execution_options(populate_existing=True)


def _etapas(departamento: str, etapas: list[PlantillaEtapaIn]) -> list[PlantillaEtapa]:
    total = len(etapas)
    return [
        PlantillaEtapa(
            departamento=departamento, orden=i, nombre=e.nombre, descripcion=e.descripcion or None,
            estados_permitidos=estados_etapa(i, total, conjunto=departamento == AmbitoPlantilla.GENERAL.value),
        )
        for i, e in enumerate(etapas, start=1)
    ]


def _etapas_iniciales(ambito: AmbitoPlantilla) -> list[PlantillaEtapa]:
    if ambito == AmbitoPlantilla.GENERAL:
        total = len(FASES_CONJUNTO)
        return [
            PlantillaEtapa(departamento=ambito.value, orden=i, nombre=nombre, descripcion=descripcion,
                           estados_permitidos=estados_etapa(i, total, conjunto=True))
            for i, (nombre, descripcion) in enumerate(FASES_CONJUNTO, start=1)
        ]
    return [
        PlantillaEtapa(departamento=ambito.value, orden=m.orden, nombre=m.nombre.value, descripcion=m.descripcion,
                       estados_permitidos=estados_etapa(m.orden, len(MACRO_ETAPAS)))
        for m in MACRO_ETAPAS
    ]


async def base(db: AsyncSession, ambito: AmbitoPlantilla) -> PlantillaProyecto:
    """La plantilla base del ámbito; si no existe (base nueva), se crea con las macro-etapas (o las fases del conjunto)."""
    plantilla = await db.scalar(_consulta().where(PlantillaProyecto.departamento == ambito.value, PlantillaProyecto.es_base))
    if plantilla is None:
        general = ambito == AmbitoPlantilla.GENERAL
        plantilla = PlantillaProyecto(
            departamento=ambito.value, nombre="Base", es_base=True, etapas=_etapas_iniciales(ambito),
            descripcion="Fases del proyecto general (conjunto)" if general else "Fases estándar del departamento",
        )
        db.add(plantilla)
        await db.flush()
    return plantilla


async def plantilla_para(db: AsyncSession, departamento: AmbitoPlantilla, id_plantilla: int | None) -> PlantillaProyecto:
    """La plantilla elegida para un proyecto del departamento, o para un conjunto con «General» (la base si no se elige)."""
    if id_plantilla is None:
        return await base(db, departamento)
    plantilla = await db.scalar(_consulta().where(PlantillaProyecto.id_plantilla_proyecto == id_plantilla))
    if plantilla is None:
        raise NotFoundError(f"Plantilla con id {id_plantilla} no existe")
    if plantilla.departamento != departamento.value:
        raise BusinessRuleError(f"La plantilla «{plantilla.nombre}» es de {plantilla.departamento}, no de {departamento.value}")
    return plantilla


async def plantilla(db: AsyncSession, departamento: DepartamentoProyecto) -> list[PlantillaEtapa]:
    """Etapas de la plantilla base (compatibilidad con `/departamentos/{d}/etapas`)."""
    return list((await base(db, departamento)).etapas)


async def _leer(db: AsyncSession, plantillas: list[PlantillaProyecto]) -> list[PlantillaProyectoRead]:
    ids = [p.id_plantilla_proyecto for p in plantillas]
    usos = dict((await db.execute(
        select(Proyecto.id_plantilla_proyecto, func.count()).where(Proyecto.id_plantilla_proyecto.in_(ids)).group_by(Proyecto.id_plantilla_proyecto)
    )).all()) if ids else {}
    return [
        PlantillaProyectoRead.model_validate(p).model_copy(update={"proyectos": usos.get(p.id_plantilla_proyecto, 0)})
        for p in plantillas
    ]


async def listar_plantillas(db: AsyncSession, departamento: AmbitoPlantilla) -> list[PlantillaProyectoRead]:
    """La base primero; luego por nombre."""
    await base(db, departamento)
    plantillas = list(await db.scalars(
        _consulta().where(PlantillaProyecto.departamento == departamento.value)
        .order_by(PlantillaProyecto.es_base.desc(), func.lower(PlantillaProyecto.nombre))
    ))
    return await _leer(db, plantillas)


async def _obtener(db: AsyncSession, id_plantilla: int) -> PlantillaProyecto:
    p = await db.scalar(_consulta().where(PlantillaProyecto.id_plantilla_proyecto == id_plantilla))
    if p is None:
        raise NotFoundError(f"Plantilla con id {id_plantilla} no existe")
    return p


async def _nombre_plantilla_libre(db: AsyncSession, departamento: str, nombre: str, excepto: int | None = None) -> None:
    stmt = select(PlantillaProyecto.id_plantilla_proyecto).where(
        PlantillaProyecto.departamento == departamento, func.lower(PlantillaProyecto.nombre) == nombre.lower()
    )
    if excepto is not None:
        stmt = stmt.where(PlantillaProyecto.id_plantilla_proyecto != excepto)
    if await db.scalar(stmt):
        raise ConflictError(f"Ya existe la plantilla «{nombre}» en {departamento}")


async def crear_plantilla(db: AsyncSession, actor: Actor, departamento: AmbitoPlantilla, data: PlantillaProyectoIn) -> PlantillaProyectoRead:
    exigir_gestion(actor, departamento.value)
    nombre = data.nombre.strip()
    await _nombre_plantilla_libre(db, departamento.value, nombre)
    if data.etapas:
        etapas = _etapas(departamento.value, data.etapas)
    else:
        origen = await plantilla_para(db, departamento, data.copiar_de)
        etapas = [
            PlantillaEtapa(departamento=departamento.value, orden=e.orden, nombre=e.nombre, descripcion=e.descripcion,
                           estados_permitidos=list(e.estados_permitidos))
            for e in origen.etapas
        ]
    nueva = PlantillaProyecto(departamento=departamento.value, nombre=nombre, descripcion=data.descripcion or None, etapas=etapas)
    db.add(nueva)
    await db.commit()
    return (await _leer(db, [await _obtener(db, nueva.id_plantilla_proyecto)]))[0]


async def actualizar_plantilla(db: AsyncSession, actor: Actor, id_plantilla: int, data: PlantillaProyectoUpdate) -> PlantillaProyectoRead:
    p = await _obtener(db, id_plantilla)
    exigir_gestion(actor, p.departamento)
    cambios = data.model_dump(exclude_unset=True)
    if cambios.get("nombre") is not None:
        nombre = cambios["nombre"].strip()
        await _nombre_plantilla_libre(db, p.departamento, nombre, excepto=id_plantilla)
        p.nombre = nombre
    elif "nombre" in cambios:
        raise BusinessRuleError("nombre no puede ser nulo")
    if "descripcion" in cambios:
        p.descripcion = cambios["descripcion"] or None
    if data.etapas is not None:
        p.etapas.clear()
        await db.flush()  # libera órdenes y nombres antes de insertar los nuevos
        p.etapas.extend(_etapas(p.departamento, data.etapas))
    await db.commit()
    return (await _leer(db, [await _obtener(db, id_plantilla)]))[0]


async def marcar_base(db: AsyncSession, actor: Actor, id_plantilla: int) -> list[PlantillaProyectoRead]:
    p = await _obtener(db, id_plantilla)
    exigir_gestion(actor, p.departamento)
    actual = await db.scalar(select(PlantillaProyecto).where(PlantillaProyecto.departamento == p.departamento, PlantillaProyecto.es_base))
    if actual is not None and actual.id_plantilla_proyecto != p.id_plantilla_proyecto:
        actual.es_base = False
        await db.flush()
    p.es_base = True
    await db.commit()
    return await listar_plantillas(db, AmbitoPlantilla(p.departamento))


async def eliminar_plantilla(db: AsyncSession, actor: Actor, id_plantilla: int) -> None:
    """Los proyectos creados con ella conservan sus etapas (solo pierden la referencia)."""
    p = await _obtener(db, id_plantilla)
    exigir_gestion(actor, p.departamento)
    if p.es_base:
        raise BusinessRuleError("La plantilla base no se elimina: marca otra como base primero")
    await db.delete(p)
    await db.commit()


async def guardar_plantilla(
    db: AsyncSession, actor: Actor, departamento: DepartamentoProyecto, data: PlantillaEtapasIn
) -> list[PlantillaEtapa]:
    """Reemplaza las etapas de la plantilla base (compatibilidad con `PUT /departamentos/{d}/etapas`)."""
    exigir_gestion(actor, departamento.value)
    p = await base(db, departamento)
    await actualizar_plantilla(db, actor, p.id_plantilla_proyecto, PlantillaProyectoUpdate(etapas=data.etapas))
    return await plantilla(db, departamento)


# ---------- Etiquetas ----------
async def listar_etiquetas(db: AsyncSession, departamento: DepartamentoProyecto | None = None) -> list[Etiqueta]:
    stmt = select(Etiqueta).order_by(Etiqueta.departamento, func.lower(Etiqueta.nombre))
    if departamento is not None:
        stmt = stmt.where(Etiqueta.departamento == departamento.value)
    return list(await db.scalars(stmt))


async def _nombre_libre(db: AsyncSession, departamento: str, nombre: str, excepto: int | None = None) -> None:
    stmt = select(Etiqueta.id_etiqueta).where(
        Etiqueta.departamento == departamento, func.lower(Etiqueta.nombre) == nombre.lower()
    )
    if excepto is not None:
        stmt = stmt.where(Etiqueta.id_etiqueta != excepto)
    if await db.scalar(stmt) is not None:
        raise ConflictError(f"Ya existe la etiqueta «{nombre}» en {departamento}")


async def crear_etiqueta(db: AsyncSession, actor: Actor, departamento: DepartamentoProyecto, data: EtiquetaIn) -> Etiqueta:
    exigir_gestion(actor, departamento.value)
    await _nombre_libre(db, departamento.value, data.nombre)
    etiqueta = Etiqueta(departamento=departamento.value, nombre=data.nombre, color=data.color.lower())
    db.add(etiqueta)
    await db.commit()
    return etiqueta


async def _obtener_etiqueta(db: AsyncSession, id_etiqueta: int) -> Etiqueta:
    etiqueta = await db.get(Etiqueta, id_etiqueta)
    if etiqueta is None:
        raise NotFoundError(f"Etiqueta con id {id_etiqueta} no existe")
    return etiqueta


async def actualizar_etiqueta(db: AsyncSession, actor: Actor, id_etiqueta: int, data: EtiquetaIn) -> Etiqueta:
    etiqueta = await _obtener_etiqueta(db, id_etiqueta)
    exigir_gestion(actor, etiqueta.departamento)
    await _nombre_libre(db, etiqueta.departamento, data.nombre, excepto=id_etiqueta)
    etiqueta.nombre, etiqueta.color = data.nombre, data.color.lower()
    await db.commit()
    return etiqueta


async def eliminar_etiqueta(db: AsyncSession, actor: Actor, id_etiqueta: int) -> None:
    """Se quita también de los proyectos que la tenían."""
    etiqueta = await _obtener_etiqueta(db, id_etiqueta)
    exigir_gestion(actor, etiqueta.departamento)
    await db.delete(etiqueta)
    await db.commit()
