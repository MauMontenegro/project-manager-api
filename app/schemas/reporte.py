from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TipoWidget = Literal["kpi", "barras", "columnas", "apiladas", "linea", "dona", "tabla"]


# ---------- Catálogo ----------
class DimensionInfo(BaseModel):
    id: str
    etiqueta: str
    valores: list[str] | None = Field(description="Valores en su orden natural; nulo si salen de los datos")
    temporal: Literal["mes", "semana"] | None
    admite_serie: bool


class MedidaInfo(BaseModel):
    id: str
    etiqueta: str
    unidad: Literal["n", "h", "%", "d"]
    descripcion: str = ""
    aditiva: bool = Field(default=True, description="Conteo o suma: se puede apilar o repartir en una dona")


class FuenteInfo(BaseModel):
    id: str
    etiqueta: str
    descripcion: str
    periodo: str = Field(description="Cómo acota el periodo a esta fuente")
    dimensiones: list[DimensionInfo]
    medidas: list[MedidaInfo]


class AlcanceReporte(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    global_: bool = Field(alias="global", description="Ve toda la DTI y puede acotar a un departamento")
    departamento: str | None = Field(description="Departamento fijo de quien no ve toda la DTI")
    departamentos: list[str]


class CatalogoReporte(BaseModel):
    alcance: AlcanceReporte
    fuentes: list[FuenteInfo]


# ---------- Consulta ----------
class ConsultaWidget(BaseModel):
    fuente: str
    medidas: list[str] = Field(min_length=1, max_length=6)
    agrupar_por: str | None = None
    serie: str | None = None
    filtros: dict[str, list[str]] = Field(default_factory=dict, description="Dimensión → valores permitidos")
    limite: int = Field(default=12, ge=2, le=50, description="Grupos máximos; el resto se junta en «Otros»")


class ConsultaReporte(ConsultaWidget):
    """Consulta de un widget con los filtros del dashboard."""

    departamento: str | None = Field(default=None, description="Solo con alcance global; si no, se usa el propio")
    id_equipo_trabajo: int | None = None
    desde: date | None = None
    hasta: date | None = None


class FilaReporte(BaseModel):
    grupo: str
    serie: str | None
    valores: list[float | None] = Field(description="Uno por medida, en el orden pedido")


class ResultadoReporte(BaseModel):
    medidas: list[MedidaInfo]
    totales: list[float | None]
    grupos: list[str]
    series: list[str]
    filas: list[FilaReporte]
    recortado: bool = Field(default=False, description="Los grupos de menor valor se juntaron en «Otros»")
    filas_origen: int


# ---------- Dashboards ----------
class Widget(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    titulo: str = Field(min_length=1, max_length=120)
    descripcion: str | None = Field(default=None, max_length=300)
    tipo: TipoWidget
    ancho: int = Field(default=6, ge=2, le=12, description="Columnas de 12")
    alto: int | None = Field(default=None, ge=120, le=1200, description="Alto en píxeles; nulo = según su contenido")
    consulta: ConsultaWidget


class FiltrosDashboard(BaseModel):
    departamento: str | None = None
    id_equipo_trabajo: int | None = None
    periodo: Literal["todo", "mes", "trimestre", "anio", "30d", "90d", "personalizado"] = "todo"
    desde: date | None = None
    hasta: date | None = None


class DashboardIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    descripcion: str | None = Field(default=None, max_length=500)
    id_origen: int | None = Field(default=None, description="Copia los widgets y filtros de una plantilla o de un dashboard propio")
    widgets: list[Widget] | None = Field(default=None, max_length=40)
    filtros: FiltrosDashboard | None = None
    plantilla: bool = Field(default=False, description="Solo Administrador: se guarda como plantilla para todos")


class DashboardUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=100)
    descripcion: str | None = Field(default=None, max_length=500)
    widgets: list[Widget] | None = Field(default=None, max_length=40)
    filtros: FiltrosDashboard | None = None
    predeterminado: bool | None = None


class DashboardRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_dashboard: int
    nombre: str
    descripcion: str | None
    es_plantilla: bool
    predeterminado: bool
    id_plantilla: int | None
    widgets: list[Widget]
    filtros: FiltrosDashboard
    fecha_actualizacion: datetime


class Dashboards(BaseModel):
    dashboards: list[DashboardRead]
    plantillas: list[DashboardRead]
