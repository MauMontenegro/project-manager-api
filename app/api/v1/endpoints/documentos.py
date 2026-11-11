from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.documento import DocumentoConfig, DocumentoRead, EnlaceRead, SubidaIn, SubidaRead
from app.services import almacenamiento, documento_service

router = APIRouter(tags=["Documentos"])
# Sin sesión: el token del enlace (vida corta, emitido tras revisar permisos) es la autorización.
publico = APIRouter(tags=["Documentos"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("/documentos/configuracion", response_model=DocumentoConfig)
async def configuracion(actor: CurrentActor):
    """Si hay almacenamiento configurado, el tamaño máximo y las extensiones permitidas."""
    return documento_service.configuracion()


@router.get("/proyectos/{id_proyecto}/documentos", response_model=list[DocumentoRead])
async def listar(
    id_proyecto: int, db: DbSession, actor: CurrentActor,
    id_tarea: Annotated[int | None, Query(description="Solo los de esa tarea")] = None,
    id_hito: Annotated[int | None, Query(description="Solo los de ese entregable")] = None,
):
    """La última versión de cada documento del proyecto, los más recientes primero."""
    return await documento_service.listar(db, actor, id_proyecto, id_tarea=id_tarea, id_hito=id_hito)


@router.get("/demanda/{id_solicitud}/documentos", response_model=list[DocumentoRead])
async def listar_de_solicitud(id_solicitud: int, db: DbSession, actor: CurrentActor):
    """Adjuntos de la solicitud, también después de aprobarla (entonces son del proyecto)."""
    return await documento_service.listar_solicitud(db, actor, id_solicitud)


@router.post("/documentos/subidas", response_model=SubidaRead, status_code=status.HTTP_201_CREATED)
async def crear_subida(data: SubidaIn, db: DbSession, actor: CurrentActor):
    """Paso 1 de 3: valida y entrega la URL firmada. Paso 2: el navegador hace el PUT del archivo a esa URL con los
    `encabezados` indicados. Paso 3: `POST /documentos/{id}/confirmar`."""
    return await documento_service.crear_subida(db, actor, data)


@router.post("/documentos/{id_documento}/confirmar", response_model=DocumentoRead)
async def confirmar(id_documento: int, db: DbSession, actor: CurrentActor):
    """Revisa que el archivo llegó completo al bucket y deja el documento disponible."""
    return await documento_service.confirmar(db, actor, id_documento)


@router.get("/documentos/{id_documento}/versiones", response_model=list[DocumentoRead])
async def versiones(id_documento: int, db: DbSession, actor: CurrentActor):
    return await documento_service.versiones(db, actor, id_documento)


@router.post("/documentos/{id_documento}/enlace", response_model=EnlaceRead)
async def enlace(
    id_documento: int, db: DbSession, actor: CurrentActor,
    en_linea: Annotated[bool, Query(description="Abrir en el navegador (solo PDF e imágenes); si no, descargar")] = False,
):
    """URL firmada de pocos minutos para descargar o ver el archivo."""
    return await documento_service.enlace(db, actor, id_documento, en_linea)


@router.delete("/documentos/{id_documento}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar(id_documento: int, db: DbSession, actor: CurrentActor):
    """Con todas sus versiones. Quien lo subió o quien gestiona el proyecto; queda en la bitácora."""
    await documento_service.eliminar(db, actor, id_documento)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@publico.put("/documentos/archivo/{token}", status_code=status.HTTP_204_NO_CONTENT)
async def subir_archivo(token: str, request: Request):
    """Modo `api` (credenciales sin cuenta de servicio): el navegador sube aquí y la API lo pasa al bucket."""
    await almacenamiento.recibir(token, request.stream())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@publico.get("/documentos/archivo/{token}", response_class=StreamingResponse)
async def descargar_archivo(token: str):
    """Modo `api`: la API transmite el archivo desde el bucket."""
    trozos, encabezados, tipo = await almacenamiento.entregar(token)
    return StreamingResponse(trozos, media_type=tipo, headers=encabezados)
