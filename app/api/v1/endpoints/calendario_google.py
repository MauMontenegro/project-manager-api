from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.calendario_google import EstadoCalendario, ReunionesMes, UrlConexion
from app.services import google_calendar_service

router = APIRouter(prefix="/calendario", tags=["Google Calendar"])
# Sin sesión: Google redirige el navegador aquí; la persona se identifica por el `state` firmado.
publico = APIRouter(prefix="/calendario", tags=["Google Calendar"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("/estado", response_model=EstadoCalendario)
async def estado(db: DbSession, actor: CurrentActor):
    """Si el servidor ofrece la conexión y si la persona ya conectó su calendario."""
    return await google_calendar_service.estado(db, actor)


@router.post("/conectar", response_model=UrlConexion)
async def conectar(actor: CurrentActor):
    """Dirección de Google a la que la app lleva a la persona para autorizar la lectura de su calendario."""
    return UrlConexion(url=google_calendar_service.url_conexion(actor))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def desconectar(db: DbSession, actor: CurrentActor):
    """Revoca el permiso en Google y olvida la conexión."""
    await google_calendar_service.desconectar(db, actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/reuniones", response_model=ReunionesMes)
async def reuniones(db: DbSession, actor: CurrentActor, mes: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None):
    """Horas en reuniones del mes (por defecto, el actual) y por semana, de quien consulta."""
    return await google_calendar_service.reuniones_mes(db, actor, mes)


@publico.get("/oauth/callback", include_in_schema=False)
async def callback(db: DbSession, code: str | None = None, state: str | None = None, error: str | None = None):
    return RedirectResponse(await google_calendar_service.completar(db, code, state, error), status_code=status.HTTP_303_SEE_OTHER)
