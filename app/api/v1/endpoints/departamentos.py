from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.models.enums import AmbitoPlantilla, DepartamentoProyecto
from app.schemas.departamento import (
    EtiquetaIn, EtiquetaRead, PlantillaEtapaRead, PlantillaEtapasIn, PlantillaProyectoIn, PlantillaProyectoRead,
    PlantillaProyectoUpdate,
)
from app.services import departamento_service

router = APIRouter(tags=["Departamentos"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("/departamentos/{departamento}/plantillas", response_model=list[PlantillaProyectoRead])
async def listar_plantillas(departamento: AmbitoPlantilla, db: DbSession):
    """Plantillas de proyecto (fases) del departamento, o las del proyecto conjunto con `General`: la base primero."""
    plantillas = await departamento_service.listar_plantillas(db, departamento)
    await db.commit()
    return plantillas


@router.post("/departamentos/{departamento}/plantillas", response_model=PlantillaProyectoRead, status_code=status.HTTP_201_CREATED)
async def crear_plantilla(departamento: AmbitoPlantilla, data: PlantillaProyectoIn, db: DbSession, actor: CurrentActor):
    """Con `etapas` propias o copiando las de `copiar_de` (o de la base). Gerente del departamento o Administrador
    (las de `General`, cualquier Gerente)."""
    return await departamento_service.crear_plantilla(db, actor, departamento, data)


@router.patch("/plantillas/{id_plantilla}", response_model=PlantillaProyectoRead)
async def actualizar_plantilla(id_plantilla: int, data: PlantillaProyectoUpdate, db: DbSession, actor: CurrentActor):
    """Nombre, descripción y, si se envían, reemplaza las etapas. Los proyectos existentes no cambian."""
    return await departamento_service.actualizar_plantilla(db, actor, id_plantilla, data)


@router.post("/plantillas/{id_plantilla}/base", response_model=list[PlantillaProyectoRead])
async def marcar_base(id_plantilla: int, db: DbSession, actor: CurrentActor):
    """La vuelve la plantilla por defecto de su departamento."""
    return await departamento_service.marcar_base(db, actor, id_plantilla)


@router.delete("/plantillas/{id_plantilla}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_plantilla(id_plantilla: int, db: DbSession, actor: CurrentActor):
    """No la base. Los proyectos creados con ella conservan sus etapas."""
    await departamento_service.eliminar_plantilla(db, actor, id_plantilla)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/departamentos/{departamento}/etapas", response_model=list[PlantillaEtapaRead])
async def obtener_etapas(departamento: DepartamentoProyecto, db: DbSession):
    """Etapas de la plantilla base del departamento."""
    etapas = await departamento_service.plantilla(db, departamento)
    await db.commit()
    return etapas


@router.put("/departamentos/{departamento}/etapas", response_model=list[PlantillaEtapaRead])
async def guardar_etapas(departamento: DepartamentoProyecto, data: PlantillaEtapasIn, db: DbSession, actor: CurrentActor):
    """Reemplaza las etapas de la plantilla base (Gerente del departamento o Administrador). Los proyectos
    existentes conservan las etapas con las que se crearon."""
    return await departamento_service.guardar_plantilla(db, actor, departamento, data)


@router.get("/etiquetas", response_model=list[EtiquetaRead])
async def listar_etiquetas(db: DbSession, departamento: DepartamentoProyecto | None = None):
    return await departamento_service.listar_etiquetas(db, departamento)


@router.post(
    "/departamentos/{departamento}/etiquetas", response_model=EtiquetaRead, status_code=status.HTTP_201_CREATED
)
async def crear_etiqueta(departamento: DepartamentoProyecto, data: EtiquetaIn, db: DbSession, actor: CurrentActor):
    return await departamento_service.crear_etiqueta(db, actor, departamento, data)


@router.patch("/etiquetas/{id_etiqueta}", response_model=EtiquetaRead)
async def actualizar_etiqueta(id_etiqueta: int, data: EtiquetaIn, db: DbSession, actor: CurrentActor):
    return await departamento_service.actualizar_etiqueta(db, actor, id_etiqueta, data)


@router.delete("/etiquetas/{id_etiqueta}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_etiqueta(id_etiqueta: int, db: DbSession, actor: CurrentActor):
    """La etiqueta se quita también de los proyectos que la tenían."""
    await departamento_service.eliminar_etiqueta(db, actor, id_etiqueta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
