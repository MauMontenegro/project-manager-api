"""Registro de horas (semana × día) y portafolio: demanda priorizada y capacidad por departamento."""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.control import (
    CapacidadDepartamento, RegistroHorasRead, ResumenHoras, SemanaHoras, SemanaHorasIn, SolicitudIn, SolicitudRead, SolicitudUpdate,
)
from app.services import demanda_service, horas_service

router = APIRouter(tags=["Horas y portafolio"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("/horas/semana", response_model=SemanaHoras)
async def semana_horas(
    db: DbSession, actor: CurrentActor,
    semana: Annotated[date | None, Query(description="Cualquier día de la semana; por omisión, la actual")] = None,
    id_usuario: Annotated[int | None, Query(description="Por omisión, quien consulta")] = None,
):
    """Tareas de la persona en la semana con sus horas registradas por día."""
    return await horas_service.semana(db, actor, id_usuario, semana)


@router.get("/horas/resumen", response_model=ResumenHoras)
async def resumen_horas(
    db: DbSession, actor: CurrentActor, desde: date, hasta: date,
    id_usuario: Annotated[int | None, Query(description="Por omisión, quien consulta")] = None,
):
    """Lo trabajado en el periodo (máx. 366 días): horas por día y por tarea, tareas finalizadas en él y capacidad
    prorrateada. La persona, el Gerente de su departamento o el Administrador."""
    return await horas_service.resumen(db, actor, id_usuario, desde, hasta)


@router.put("/horas/semana", response_model=SemanaHoras)
async def guardar_horas(data: SemanaHorasIn, db: DbSession, actor: CurrentActor):
    """Crea, cambia o (con 0) borra registros por tarea y día. Actualiza las horas reales y el costo ejercido."""
    return await horas_service.guardar_semana(db, actor, data)


@router.get("/tareas/{id_tarea}/horas", response_model=list[RegistroHorasRead])
async def horas_tarea(id_tarea: int, db: DbSession, actor: CurrentActor):
    return await horas_service.de_tarea(db, actor, id_tarea)


@router.get("/demanda", response_model=list[SolicitudRead])
async def listar_demanda(db: DbSession, actor: CurrentActor):
    """Por puntaje (mayor primero). Gerente y Administrador ven todas; los demás, las suyas."""
    return await demanda_service.listar(db, actor)


@router.post("/demanda", response_model=SolicitudRead, status_code=status.HTTP_201_CREATED)
async def crear_solicitud(data: SolicitudIn, db: DbSession, actor: CurrentActor):
    return await demanda_service.crear(db, actor, data)


@router.patch("/demanda/{id_solicitud}", response_model=SolicitudRead)
async def actualizar_solicitud(id_solicitud: int, data: SolicitudUpdate, db: DbSession, actor: CurrentActor):
    return await demanda_service.actualizar(db, actor, id_solicitud, data)


@router.post("/demanda/{id_solicitud}/retirar", response_model=SolicitudRead)
async def retirar_solicitud(id_solicitud: int, db: DbSession, actor: CurrentActor):
    """Quien la registró, mientras está `Solicitado`: queda como `Retirada` (no se borra)."""
    return await demanda_service.retirar(db, actor, id_solicitud)


@router.get("/portafolio/capacidad", response_model=list[CapacidadDepartamento])
async def capacidad_portafolio(
    db: DbSession, actor: CurrentActor, meses: Annotated[int, Query(ge=1, le=12)] = 6,
):
    """Por departamento y mes: capacidad planificable, horas comprometidas y demanda en cartera."""
    return await demanda_service.capacidad_vs_demanda(db, actor, meses)
