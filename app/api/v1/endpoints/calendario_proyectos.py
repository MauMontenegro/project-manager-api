from datetime import date
from typing import Annotated, get_args

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import BusinessRuleError
from app.core.security import CurrentActor
from app.schemas.calendario_proyectos import CapaCalendario, EventoCalendario
from app.services import calendario_proyectos_service, visibilidad

router = APIRouter(prefix="/calendario-proyectos", tags=["Proyectos"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
MAX_DIAS = 62
MAX_IDS = 1000


@router.get("", response_model=list[EventoCalendario])
async def eventos_calendario(
    db: DbSession,
    actor: CurrentActor,
    ids: Annotated[str, Query(description="Ids de proyectos y subproyectos separados por comas (los del portafolio filtrado)")],
    desde: date,
    hasta: date,
    capas: Annotated[list[CapaCalendario] | None, Query(description="Sin capas, todas")] = None,
    atrasados: Annotated[bool, Query(description="Incluir también lo abierto con fecha vencida fuera del rango")] = False,
):
    """Hitos, cambios de etapa, vencimientos de tareas, bloqueos, pagos a proveedores, ausencias y revisiones de riesgo
    entre `desde` y `hasta` (hasta 62 días) de los proyectos dados; con `atrasados`, también todo lo abierto cuya fecha
    ya pasó. Solo los de proyectos que el rol puede ver."""
    if hasta < desde or (hasta - desde).days > MAX_DIAS:
        raise BusinessRuleError(f"El rango debe ir hacia adelante y abarcar como máximo {MAX_DIAS} días")
    try:
        pedidos = {int(i) for i in ids.split(",") if i.strip()}
    except ValueError as e:
        raise BusinessRuleError("`ids` debe ser una lista de números separados por comas") from e
    if len(pedidos) > MAX_IDS:
        raise BusinessRuleError(f"Como máximo {MAX_IDS} proyectos por consulta")
    visibles = await visibilidad.ids_visibles(db, actor)
    if visibles is not None:
        pedidos &= set(visibles)
    return await calendario_proyectos_service.eventos(
        db, actor, sorted(pedidos), desde, hasta, capas or get_args(CapaCalendario), atrasados=atrasados,
    )
