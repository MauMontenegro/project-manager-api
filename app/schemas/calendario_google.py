from datetime import date, datetime

from pydantic import BaseModel, Field


class EstadoCalendario(BaseModel):
    disponible: bool = Field(description="El servidor tiene configurado el cliente OAuth de Google")
    conectado: bool
    correo_google: str | None
    fecha_conexion: datetime | None


class UrlConexion(BaseModel):
    url: str


class SemanaReuniones(BaseModel):
    inicio: date = Field(description="Lunes de la semana")
    horas: float


class ReunionesMes(BaseModel):
    mes: str = Field(description="AAAA-MM")
    horas: float
    reuniones: int
    semanas: list[SemanaReuniones] = Field(description="Semanas que tocan el mes; solo cuentan las horas dentro del mes")
    correo_google: str
    calculado: datetime
