from datetime import datetime

from pydantic import BaseModel, Field


class EstadoIA(BaseModel):
    habilitada: bool


class RedactarSolicitudIn(BaseModel):
    titulo: str = Field(default="", max_length=200)
    descripcion: str = Field(min_length=1, max_length=5000)
    id_empresa: int | None = None
    id_area: int | None = None


class RedaccionSolicitud(BaseModel):
    """Propuesta de la IA: no se guarda; la persona decide si la usa."""
    texto: str
    faltantes: list[str] = Field(default_factory=list, description="Preguntas cortas sobre lo que falta para evaluarla")


class DefinicionProyecto(BaseModel):
    """Propuesta de la IA para la definición del proyecto al aprobar una solicitud: no se guarda."""
    objetivo: str
    alcance: str
    fuera_de_alcance: str


class PromptIARead(BaseModel):
    clave: str
    modulo: str = Field(description="Parte de la plataforma donde se usa")
    nombre: str
    uso: str = Field(description="Dónde se usa y qué recibe")
    instrucciones: str
    original: str
    personalizado: bool
    fecha_actualizacion: datetime | None
    actualizado_por: str | None


class PromptIAIn(BaseModel):
    instrucciones: str = Field(min_length=20, max_length=20000)
