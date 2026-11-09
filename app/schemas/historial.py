"""Historial auditable del proyecto (bitácora) y notas de la PMO."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BitacoraProyectoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_bitacora: int
    fecha: datetime
    id_actor: int | None
    actor_nombre: str
    entidad: str = Field(description="proyecto, tarea, hito, asignacion o nota")
    id_entidad: int
    id_proyecto: int | None
    accion: str
    resumen: str
    cambios: dict[str, Any] | None
    titulo_tarea: str | None = Field(default=None, description="Si la entrada es de una tarea que aún existe")
    nombre_proyecto: str | None = Field(default=None, description="Útil en un conjunto: de qué subproyecto es")
    departamento: str | None = None


class BitacoraProyectoPage(BaseModel):
    items: list[BitacoraProyectoRead]
    total: int
    limit: int
    offset: int


class NotaIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    texto: str = Field(min_length=1, max_length=10000)
    fijada: bool = False


class NotaUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    texto: str | None = Field(default=None, min_length=1, max_length=10000)
    fijada: bool | None = None


class NotaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_nota: int
    id_proyecto: int
    id_autor: int | None
    autor_nombre: str
    texto: str
    fijada: bool
    fecha_creacion: datetime
    fecha_edicion: datetime | None
