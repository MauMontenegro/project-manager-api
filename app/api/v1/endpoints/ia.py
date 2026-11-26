import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import TooManyRequestsError
from app.core.security import CurrentActor, exigir
from app.schemas.ia import DefinicionProyecto, EstadoIA, PromptIAIn, PromptIARead, RedaccionSolicitud, RedactarSolicitudIn
from app.services import ia_service

router = APIRouter(prefix="/ia", tags=["IA asistida"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
_peticiones: dict[int, deque[float]] = defaultdict(deque)
VENTANA_S = 10 * 60


def _frenar(actor) -> None:
    exigir(actor.id_usuario is not None and not actor.asistente, "Solo una persona del Equipo con sesión puede usar la IA")
    recientes = _peticiones[actor.id_usuario]
    limite = time.monotonic() - VENTANA_S
    while recientes and recientes[0] < limite:
        recientes.popleft()
    if len(recientes) >= settings.IA_MAX_PETICIONES:
        raise TooManyRequestsError("Usaste la IA muchas veces seguidas. Espera unos minutos.")
    recientes.append(time.monotonic())


@router.get("/estado", response_model=EstadoIA)
async def estado():
    """Si la IA asistida está configurada: sin ella, la app no muestra sus botones."""
    return EstadoIA(habilitada=ia_service.habilitada())


@router.post("/redactar-solicitud", response_model=RedaccionSolicitud)
async def redactar_solicitud(data: RedactarSolicitudIn, db: DbSession, actor: CurrentActor):
    """Propone una redacción más clara del «Problema o necesidad» de una solicitud. No guarda nada."""
    _frenar(actor)
    return await ia_service.redactar_solicitud(db, data)


@router.post("/definir-proyecto/{id_solicitud}", response_model=DefinicionProyecto)
async def definir_proyecto(id_solicitud: int, db: DbSession, actor: CurrentActor):
    """Propone objetivo, alcance y fuera de alcance del proyecto que nace de esta solicitud. No guarda nada."""
    _frenar(actor)
    return await ia_service.definir_proyecto(db, actor, id_solicitud)


@router.get("/prompts", response_model=list[PromptIARead])
async def listar_prompts(db: DbSession, actor: CurrentActor):
    """Solo Administrador: instrucciones vigentes de cada uso de la IA, con su original."""
    return await ia_service.listar_prompts(db, actor)


@router.put("/prompts/{clave}", response_model=PromptIARead)
async def guardar_prompt(clave: str, data: PromptIAIn, db: DbSession, actor: CurrentActor):
    """Solo Administrador. Igual al original equivale a restaurarlo."""
    return await ia_service.guardar_prompt(db, actor, clave, data)


@router.delete("/prompts/{clave}", response_model=PromptIARead)
async def restaurar_prompt(clave: str, db: DbSession, actor: CurrentActor):
    """Solo Administrador: vuelve a las instrucciones originales."""
    return await ia_service.restaurar_prompt(db, actor, clave)
