from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.hito import HitoCreate, HitoEstadoIn, HitoRead, HitoUpdate
from app.services import hito_service, visibilidad

router = APIRouter(prefix="/proyectos/{id_proyecto}/hitos", tags=["Hitos y entregables"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[HitoRead])
async def listar_hitos(
    id_proyecto: int, db: DbSession, actor: CurrentActor,
    id_tarea: Annotated[int | None, Query(description="Solo los de esa tarea")] = None,
):
    """Del proyecto, sus etapas y sus tareas (un conjunto incluye los de sus subproyectos), por fecha comprometida."""
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    return await hito_service.listar(db, id_proyecto, id_tarea=id_tarea)


@router.post("", response_model=HitoRead, status_code=status.HTTP_201_CREATED)
async def crear_hito(id_proyecto: int, data: HitoCreate, db: DbSession, actor: CurrentActor):
    """Del proyecto, de una etapa o de una tarea. Quien gestiona el proyecto."""
    return await hito_service.crear(db, actor, id_proyecto, data)


@router.patch("/{id_hito}", response_model=HitoRead)
async def actualizar_hito(id_proyecto: int, id_hito: int, data: HitoUpdate, db: DbSession, actor: CurrentActor):
    return await hito_service.actualizar(db, actor, id_proyecto, id_hito, data)


@router.post("/{id_hito}/estado", response_model=HitoRead)
async def cambiar_estado_hito(id_proyecto: int, id_hito: int, data: HitoEstadoIn, db: DbSession, actor: CurrentActor):
    """Entregar (persona de la tarea o quien gestiona), aprobar o rechazar (Product Owner, o quien gestiona en su
    nombre) o reabrir (quien gestiona)."""
    return await hito_service.cambiar_estado(db, actor, id_proyecto, id_hito, data)


@router.delete("/{id_hito}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_hito(id_proyecto: int, id_hito: int, db: DbSession, actor: CurrentActor):
    await hito_service.eliminar(db, actor, id_proyecto, id_hito)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
