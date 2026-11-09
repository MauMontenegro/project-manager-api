import csv
import io
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.historial import BitacoraProyectoPage, NotaIn, NotaRead, NotaUpdate
from app.services import auditoria_service, calendario, nota_service, visibilidad

router = APIRouter(prefix="/proyectos/{id_proyecto}", tags=["Bitácora y notas"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
Entidad = Literal["proyecto", "tarea", "hito", "asignacion", "nota", "documento"]


@router.get("/bitacora", response_model=BitacoraProyectoPage)
async def bitacora_proyecto(
    id_proyecto: int, db: DbSession, actor: CurrentActor,
    entidad: Annotated[Entidad | None, Query(description="Solo las entradas de ese tipo")] = None,
    id_actor: Annotated[int | None, Query(description="Solo lo que hizo esa persona")] = None,
    desde: Annotated[date | None, Query(description="Fecha local, inclusiva")] = None,
    hasta: Annotated[date | None, Query(description="Fecha local, inclusiva")] = None,
    buscar: Annotated[str | None, Query(max_length=100, description="Texto en el resumen")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Historial auditable: quién cambió qué y cuándo en el proyecto, sus tareas, entregables, asignaciones y notas
    (un conjunto incluye a sus subproyectos). Las entradas no se pueden modificar ni borrar. Quien ve el proyecto."""
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    items, total = await auditoria_service.historial_proyecto(
        db, id_proyecto, entidad=entidad, id_actor=id_actor, desde=desde, hasta=hasta,
        buscar=(buscar or "").strip() or None, limit=limit, offset=offset,
    )
    return BitacoraProyectoPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/bitacora/exportar", response_class=Response)
async def exportar_bitacora(
    id_proyecto: int, db: DbSession, actor: CurrentActor,
    entidad: Entidad | None = None, id_actor: int | None = None, desde: date | None = None, hasta: date | None = None,
    buscar: Annotated[str | None, Query(max_length=100)] = None,
):
    """La bitácora (con los mismos filtros) en CSV, para auditoría."""
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    items, _ = await auditoria_service.historial_proyecto(
        db, id_proyecto, entidad=entidad, id_actor=id_actor, desde=desde, hasta=hasta,
        buscar=(buscar or "").strip() or None, limit=50_000,
    )
    salida = io.StringIO()
    w = csv.writer(salida)
    w.writerow(["id", "fecha", "persona", "tipo", "id_elemento", "tarea", "proyecto", "accion", "resumen", "cambios"])
    for b in items:
        cambios = "; ".join(f"{c}: {a} → {d}" for c, (a, d) in (b.cambios or {}).items())
        w.writerow([
            b.id_bitacora, b.fecha.astimezone(calendario.zona()).strftime("%Y-%m-%d %H:%M:%S"), b.actor_nombre, b.entidad,
            b.id_entidad, b.titulo_tarea or "", b.nombre_proyecto or "", b.accion, b.resumen, cambios,
        ])
    # BOM para que Excel lea bien los acentos.
    return Response(
        content="﻿" + salida.getvalue(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bitacora-proyecto-{id_proyecto}.csv"'},
    )


@router.get("/notas", response_model=list[NotaRead])
async def listar_notas(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """Fijadas primero, luego las más recientes."""
    return await nota_service.listar(db, actor, id_proyecto)


@router.post("/notas", response_model=NotaRead, status_code=status.HTTP_201_CREATED)
async def crear_nota(id_proyecto: int, data: NotaIn, db: DbSession, actor: CurrentActor):
    """Quien ve el proyecto. Fijarla al crear: quien gestiona el proyecto."""
    return await nota_service.crear(db, actor, id_proyecto, data)


@router.patch("/notas/{id_nota}", response_model=NotaRead)
async def actualizar_nota(id_proyecto: int, id_nota: int, data: NotaUpdate, db: DbSession, actor: CurrentActor):
    """El texto, solo su autor; fijar/desfijar, el autor o quien gestiona el proyecto. Queda en la bitácora."""
    return await nota_service.actualizar(db, actor, id_proyecto, id_nota, data)


@router.delete("/notas/{id_nota}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_nota(id_proyecto: int, id_nota: int, db: DbSession, actor: CurrentActor):
    """El autor o quien gestiona el proyecto. El texto queda en la bitácora."""
    await nota_service.eliminar(db, actor, id_proyecto, id_nota)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
