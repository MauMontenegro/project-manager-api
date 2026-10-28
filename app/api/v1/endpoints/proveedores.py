from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.proveedor import ContratoProyectoRead, ProveedorIn, ProveedorRead, ProveedorUpdate
from app.services import contrato_service, proveedor_service

router = APIRouter(prefix="/proveedores", tags=["Proveedores"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[ProveedorRead])
async def listar(db: DbSession, actor: CurrentActor, activo: Annotated[bool | None, Query(description="Solo activos o inactivos")] = None):
    """Catálogo con sus contratos (de los proyectos visibles) y recursos externos. Montos, solo Gerente o Administrador."""
    return await proveedor_service.listar(db, actor, activo=activo)


@router.post("", response_model=ProveedorRead, status_code=status.HTTP_201_CREATED)
async def crear(data: ProveedorIn, db: DbSession, actor: CurrentActor):
    """Gerentes o Administrador."""
    return await proveedor_service.crear(db, actor, data)


@router.get("/{id_proveedor}", response_model=ProveedorRead)
async def obtener(id_proveedor: int, db: DbSession, actor: CurrentActor):
    return await proveedor_service.obtener(db, actor, id_proveedor)


@router.get("/{id_proveedor}/contratos", response_model=list[ContratoProyectoRead])
async def contratos(id_proveedor: int, db: DbSession, actor: CurrentActor):
    """Sus contratos en los proyectos que quien consulta puede ver, con pagos y avance."""
    return await contrato_service.listar_de_proveedor(db, actor, id_proveedor)


@router.patch("/{id_proveedor}", response_model=ProveedorRead)
async def actualizar(id_proveedor: int, data: ProveedorUpdate, db: DbSession, actor: CurrentActor):
    """Gerentes o Administrador. `activo=false` lo retira de contratos y recursos nuevos."""
    return await proveedor_service.actualizar(db, actor, id_proveedor, data)


@router.delete("/{id_proveedor}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar(id_proveedor: int, db: DbSession, actor: CurrentActor):
    """`409` si tiene contratos, tareas o recursos externos (desactívalo). Gerentes o Administrador."""
    await proveedor_service.eliminar(db, actor, id_proveedor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
