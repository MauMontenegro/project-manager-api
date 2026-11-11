from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DocumentoConfig(BaseModel):
    habilitado: bool = Field(description="Hay bucket configurado: sin él, la app oculta los documentos")
    max_bytes: int
    extensiones: list[str] = Field(description="Extensiones permitidas, sin punto")


class SubidaIn(BaseModel):
    id_proyecto: int | None = Field(default=None, description="Este o `id_solicitud`, salvo en una nueva versión (se toma de la anterior)")
    id_solicitud: int | None = Field(default=None, description="Adjunto de una solicitud de proyecto; al aprobarla pasa al proyecto")
    id_tarea: int | None = Field(default=None, description="Tarea del proyecto a la que pertenece")
    id_hito: int | None = Field(default=None, description="Entregable o hito del proyecto al que pertenece")
    id_documento_anterior: int | None = Field(
        default=None, description="Sube una nueva versión de ese documento (conserva su proyecto, tarea y entregable)"
    )
    nombre: str = Field(min_length=1, max_length=255, description="Nombre original del archivo, con extensión")
    tamano_bytes: int = Field(gt=0)
    descripcion: str | None = Field(default=None, max_length=2000)


class DocumentoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_documento: int
    id_grupo: int
    version: int
    id_proyecto: int | None
    id_solicitud: int | None
    id_tarea: int | None
    id_hito: int | None
    nombre: str
    descripcion: str | None
    content_type: str
    tamano_bytes: int
    estado: str
    id_subido_por: int | None
    subido_por_nombre: str
    fecha_subida: datetime
    titulo_tarea: str | None = None
    nombre_hito: str | None = None
    versiones: int = Field(default=1, description="Cuántas versiones activas tiene el documento")
    puede_eliminar: bool = False


class SubidaRead(BaseModel):
    documento: DocumentoRead
    url: str = Field(description="URL firmada para un PUT del archivo, directo a Cloud Storage")
    metodo: str = "PUT"
    encabezados: dict[str, str] = Field(description="Encabezados que el PUT debe enviar tal cual")
    expira: datetime


class EnlaceRead(BaseModel):
    url: str
    expira: datetime
