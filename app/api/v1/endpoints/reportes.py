from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import NotFoundError
from app.core.security import CurrentActor
from app.schemas.reporte import (
    CatalogoReporte, ConsultaReporte, DashboardIn, DashboardRead, Dashboards, DashboardUpdate, ResultadoReporte,
)
from app.services import dashboard_service, informe_service, reporte_service

router = APIRouter(prefix="/reportes", tags=["Reportes"])
# Sin sesión: el enlace de un informe compartido (su token es la llave y vence).
publico = APIRouter(tags=["Reportes"])

DbSession = Annotated[AsyncSession, Depends(get_db)]


@router.get("/catalogo", response_model=CatalogoReporte, response_model_by_alias=True)
async def catalogo(actor: CurrentActor):
    """Fuentes, dimensiones y medidas disponibles, y el alcance de quien consulta. Gerentes y Administrador."""
    return reporte_service.catalogo(actor)


@router.post("/consulta", response_model=ResultadoReporte)
async def consulta(data: ConsultaReporte, db: DbSession, actor: CurrentActor):
    """Calcula un widget. Un Gerente siempre recibe solo su departamento."""
    return await reporte_service.consultar(db, actor, data)


@router.get("/dashboards", response_model=Dashboards)
async def listar(db: DbSession, actor: CurrentActor):
    """Dashboards propios y plantillas. La primera vez, copia la plantilla general como «Mi dashboard»."""
    return await dashboard_service.listar(db, actor)


@router.post("/dashboards", response_model=DashboardRead, status_code=status.HTTP_201_CREATED)
async def crear(data: DashboardIn, db: DbSession, actor: CurrentActor):
    """En blanco, desde una plantilla o duplicando uno propio (`id_origen`). Con `plantilla`, solo Administrador."""
    return await dashboard_service.crear(db, actor, data)


@router.patch("/dashboards/{id_dashboard}", response_model=DashboardRead)
async def actualizar(id_dashboard: int, data: DashboardUpdate, db: DbSession, actor: CurrentActor):
    """`widgets` reemplaza la lista completa. Las plantillas, solo el Administrador."""
    return await dashboard_service.actualizar(db, actor, id_dashboard, data)


@router.post("/dashboards/{id_dashboard}/restablecer", response_model=DashboardRead)
async def restablecer(id_dashboard: int, db: DbSession, actor: CurrentActor):
    """Vuelve a los widgets y filtros de la plantilla de la que se copió."""
    return await dashboard_service.restablecer(db, actor, id_dashboard)


@router.delete("/dashboards/{id_dashboard}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar(id_dashboard: int, db: DbSession, actor: CurrentActor):
    await dashboard_service.eliminar(db, actor, id_dashboard)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _pdf(contenido: bytes, nombre: str, descargar: bool) -> Response:
    disposicion = "attachment" if descargar else "inline"
    return Response(
        contenido, media_type="application/pdf",
        headers={
            "Content-Disposition": f"{disposicion}; filename=\"informe.pdf\"; filename*=UTF-8''{quote(nombre)}",
            "Cache-Control": "private, no-store",
            "X-Robots-Tag": "noindex",
        },
    )


@router.get("/dashboards/{id_dashboard}/pdf", response_class=Response)
async def pdf(id_dashboard: int, db: DbSession, actor: CurrentActor):
    """Informe PDF del dashboard completo, con sus filtros guardados y el alcance de quien lo pide."""
    dashboard = await dashboard_service.obtener(db, actor, id_dashboard)
    contenido, datos = await informe_service.generar(db, actor, dashboard)
    return _pdf(contenido, datos.nombre_archivo, descargar=True)


@publico.get("/informes/{token}", response_class=Response)
async def informe_compartido(token: str, db: DbSession):
    """Informe compartido en Google Chat. `404` si no existe o ya venció."""
    informe = await informe_service.obtener_publico(db, token)
    if informe is None:
        raise NotFoundError("Este informe no existe o su enlace ya venció")
    return _pdf(informe.contenido, informe.nombre_archivo, descargar=False)
