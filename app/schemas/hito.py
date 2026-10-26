from datetime import date, datetime

from pydantic import BaseModel, Field, model_validator

from app.models.enums import EstadoHito, TipoHito


class HitoCreate(BaseModel):
    """Del proyecto (sin etapa ni tarea), de una etapa o de una tarea. Sin fecha, uno de tarea toma la fecha límite
    de la tarea y uno de etapa, su fin estimado. Un `Hito` siempre lleva fecha."""

    tipo: TipoHito = TipoHito.ENTREGABLE
    nombre_entregable: str = Field(min_length=1, max_length=200)
    descripcion: str | None = Field(default=None, max_length=2000)
    id_etapa: int | None = None
    id_tarea: int | None = None
    fecha_comprometida: date | None = None

    @model_validator(mode="after")
    def validar(self) -> "HitoCreate":
        if self.id_etapa is not None and self.id_tarea is not None:
            raise ValueError("Un hito es de una etapa o de una tarea, no de ambas")
        return self


class HitoUpdate(BaseModel):
    tipo: TipoHito | None = None
    nombre_entregable: str | None = Field(default=None, min_length=1, max_length=200)
    descripcion: str | None = Field(default=None, max_length=2000)
    fecha_comprometida: date | None = None


class HitoEstadoIn(BaseModel):
    """`Entregado` (la persona de la tarea o quien gestiona): con evidencia opcional. `Aprobado` / `Rechazado` (el
    Product Owner, o quien gestiona en su nombre): el rechazo exige comentario. `Pendiente`: lo reabre (quien gestiona)."""

    estado: EstadoHito
    comentario: str | None = Field(default=None, max_length=2000)
    url_evidencia: str | None = Field(default=None, max_length=500, description="Enlace al entregable (documento, carpeta…)")
    fecha_entrega_real: date | None = Field(default=None, description="Al entregar; por defecto hoy")


class HitoRead(BaseModel):
    id_hito: int
    id_proyecto: int
    departamento: str | None = Field(description="Del proyecto del hito (en un conjunto, la parte a la que pertenece)")
    tipo: TipoHito
    nombre_entregable: str
    descripcion: str | None
    id_etapa: int | None = Field(description="La suya o, si es de una tarea, la de la tarea")
    nombre_etapa: str | None
    orden_etapa: int | None
    id_tarea: int | None
    titulo_tarea: str | None
    id_responsable: int | None = Field(description="Persona de la tarea: puede entregarlo")
    fecha_comprometida: date | None
    fecha_entrega_real: date | None
    url_evidencia: str | None
    estado_hito: EstadoHito
    atrasado: bool = Field(description="Sin entregar (o rechazado) con la fecha comprometida vencida")
    comentario_revision: str | None
    fecha_revision: datetime | None
    revisado_por_nombre: str | None
    fecha_creacion: datetime
