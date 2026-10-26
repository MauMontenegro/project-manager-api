import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import NotFoundError, UnauthorizedError
from app.core.security import CurrentActor
from app.schemas.envio import (
    CanalChatIn, CanalChatRead, CanalChatUpdate, EnvioAhora, EnvioIn, EnvioRead, EnvioUpdate, ResultadoEjecucion,
    ResultadoEnvio,
)
from app.services import envio_service

router = APIRouter(prefix="/envios", tags=["Envíos a Google Chat"])
# Sin sesión de usuario: lo llama Cloud Scheduler con la clave compartida.
publico = APIRouter(prefix="/envios", tags=["Envíos a Google Chat"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


# ---------- Canales ----------
@router.get("/canales", response_model=list[CanalChatRead])
async def listar_canales(db: DbSession, actor: CurrentActor):
    """Espacios de Google Chat registrados (sin la URL del webhook). Gerentes y Administrador."""
    return await envio_service.listar_canales(db, actor)


@router.post("/canales", response_model=CanalChatRead, status_code=status.HTTP_201_CREATED)
async def crear_canal(data: CanalChatIn, db: DbSession, actor: CurrentActor):
    """Solo Administrador. `webhook_url`: el webhook entrante del espacio (chat.googleapis.com)."""
    return await envio_service.crear_canal(db, actor, data)


@router.patch("/canales/{id_canal}", response_model=CanalChatRead)
async def actualizar_canal(id_canal: int, data: CanalChatUpdate, db: DbSession, actor: CurrentActor):
    return await envio_service.actualizar_canal(db, actor, id_canal, data)


@router.delete("/canales/{id_canal}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_canal(id_canal: int, db: DbSession, actor: CurrentActor):
    """Borra también sus envíos programados. Solo Administrador."""
    await envio_service.eliminar_canal(db, actor, id_canal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/canales/{id_canal}/probar", response_model=ResultadoEnvio)
async def probar_canal(id_canal: int, db: DbSession, actor: CurrentActor):
    """Publica un mensaje de prueba en el espacio. Solo Administrador."""
    return await envio_service.probar_canal(db, actor, id_canal)


# ---------- Envíos ----------
@router.post("/ahora", response_model=ResultadoEnvio)
async def enviar_ahora(data: EnvioAhora, db: DbSession, actor: CurrentActor):
    """Envía ya un dashboard (todos o algunos widgets), con el alcance de quien lo envía."""
    return await envio_service.enviar_ahora(db, actor, data)


@router.get("", response_model=list[EnvioRead])
async def listar(db: DbSession, actor: CurrentActor):
    """Envíos programados propios; el Administrador ve todos."""
    return await envio_service.listar_envios(db, actor)


@router.post("", response_model=EnvioRead, status_code=status.HTTP_201_CREATED)
async def crear(data: EnvioIn, db: DbSession, actor: CurrentActor):
    return await envio_service.crear_envio(db, actor, data)


@router.patch("/{id_envio}", response_model=EnvioRead)
async def actualizar(id_envio: int, data: EnvioUpdate, db: DbSession, actor: CurrentActor):
    return await envio_service.actualizar_envio(db, actor, id_envio, data)


@router.delete("/{id_envio}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar(id_envio: int, db: DbSession, actor: CurrentActor):
    await envio_service.eliminar_envio(db, actor, id_envio)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{id_envio}/enviar", response_model=ResultadoEnvio)
async def enviar(id_envio: int, db: DbSession, actor: CurrentActor):
    """Lo envía ya, sin esperar ni mover su próxima fecha."""
    return await envio_service.enviar_programado_ahora(db, actor, id_envio)


@publico.post("/ejecutar", response_model=ResultadoEjecucion)
async def ejecutar(db: DbSession, x_envios_clave: Annotated[str | None, Header()] = None):
    """Envía los programados que ya tocan. Para Cloud Scheduler (cabecera `X-Envios-Clave`); sin `ENVIOS_CLAVE`
    configurada, no existe."""
    if not settings.ENVIOS_CLAVE:
        raise NotFoundError("Not Found")
    if not x_envios_clave or not secrets.compare_digest(x_envios_clave, settings.ENVIOS_CLAVE):
        raise UnauthorizedError("Clave de envíos inválida")
    return await envio_service.ejecutar_pendientes(db)
