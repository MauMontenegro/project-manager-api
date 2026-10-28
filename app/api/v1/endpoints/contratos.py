from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.proveedor import ContratoIn, ContratoRead, ContratoUpdate, PagoIn, PagoUpdate
from app.services import contrato_service

router = APIRouter(prefix="/proyectos/{id_proyecto}/proveedores", tags=["Proveedores"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[ContratoRead])
async def listar(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """Proveedores del proyecto (desde un subproyecto, los de su conjunto) con contrato, pagos y avance de sus tareas.
    Montos, solo Gerente o Administrador."""
    return await contrato_service.listar(db, actor, id_proyecto)


@router.post("", response_model=ContratoRead, status_code=status.HTTP_201_CREATED)
async def crear(id_proyecto: int, data: ContratoIn, db: DbSession, actor: CurrentActor):
    """En un proyecto de primer nivel (normal o conjunto). Quien gestiona el proyecto y ve costos."""
    return await contrato_service.crear(db, actor, id_proyecto, data)


@router.patch("/{id_contrato}", response_model=ContratoRead)
async def actualizar(id_proyecto: int, id_contrato: int, data: ContratoUpdate, db: DbSession, actor: CurrentActor):
    return await contrato_service.actualizar(db, actor, id_proyecto, id_contrato, data)


@router.delete("/{id_contrato}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar(id_proyecto: int, id_contrato: int, db: DbSession, actor: CurrentActor):
    """`409` si el proveedor tiene tareas en el proyecto o pagos registrados."""
    await contrato_service.eliminar(db, actor, id_proyecto, id_contrato)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{id_contrato}/pagos", response_model=ContratoRead, status_code=status.HTTP_201_CREATED)
async def crear_pago(id_proyecto: int, id_contrato: int, data: PagoIn, db: DbSession, actor: CurrentActor):
    """La suma de los pagos no excede el contrato. Con `id_hito`, se libera al aprobarse ese entregable."""
    return await contrato_service.crear_pago(db, actor, id_proyecto, id_contrato, data)


@router.patch("/{id_contrato}/pagos/{id_pago}", response_model=ContratoRead)
async def actualizar_pago(id_proyecto: int, id_contrato: int, id_pago: int, data: PagoUpdate, db: DbSession, actor: CurrentActor):
    """`fecha_pago` registra el pago (solo si está liberado); `null` lo deshace."""
    return await contrato_service.actualizar_pago(db, actor, id_proyecto, id_contrato, id_pago, data)


@router.delete("/{id_contrato}/pagos/{id_pago}", response_model=ContratoRead)
async def eliminar_pago(id_proyecto: int, id_contrato: int, id_pago: int, db: DbSession, actor: CurrentActor):
    """Solo los que no se han registrado como pagados."""
    return await contrato_service.eliminar_pago(db, actor, id_proyecto, id_contrato, id_pago)
