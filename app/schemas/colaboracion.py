from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class Involucrado(BaseModel):
    id_usuario: int
    nombre: str
    es_lider: bool


class ComentarioCreate(BaseModel):
    texto: str = Field(min_length=1, max_length=4000)
    menciones: list[int] = Field(default_factory=list, description="Personas del proyecto mencionadas con @")


class PersonaMencionada(BaseModel):
    id_usuario: int
    nombre: str


class EventoTarea(BaseModel):
    """Una entrada de la línea de tiempo de la tarea: un cambio (bitácora) o un comentario."""

    tipo: Literal["cambio", "comentario"]
    fecha: datetime
    id_actor: int | None
    actor_nombre: str
    # cambio
    accion: str | None = None
    resumen: str | None = None
    cambios: dict[str, Any] | None = None
    # comentario
    id_comentario: int | None = None
    texto: str | None = None
    menciones: list[PersonaMencionada] = Field(default_factory=list)


class Notificacion(BaseModel):
    """Una mención en una tarea (`id_mencion`) o el aviso de una solicitud (`id_aviso`): por evaluar o, para quien
    la registró, aprobada o rechazada (`tipo_aviso`)."""

    id_mencion: int | None = None
    id_aviso: int | None = None
    leida: bool
    fecha: datetime
    autor_nombre: str
    texto: str
    id_tarea: int | None = None
    titulo_tarea: str | None = None
    id_solicitud: int | None = None
    tipo_aviso: str | None = None
    # Solo en un aviso de rechazo.
    motivo: str | None = None
    # Nulos en una tarea recurrente (operación): entonces viene `id_recurrente`.
    id_proyecto: int | None = None
    nombre_proyecto: str | None = None
    id_recurrente: int | None = None


class Notificaciones(BaseModel):
    no_leidas: int
    items: list[Notificacion]
