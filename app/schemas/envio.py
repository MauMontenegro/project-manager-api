from datetime import datetime, time
from typing import Literal

from pydantic import BaseModel, Field

Frecuencia = Literal["Diaria", "Semanal", "Mensual"]


class CanalChatIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    webhook_url: str = Field(min_length=1, max_length=2000, description="Webhook entrante del espacio de Google Chat")


class CanalChatUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=100)
    webhook_url: str | None = Field(default=None, min_length=1, max_length=2000)


class CanalChatRead(BaseModel):
    id_canal: int
    nombre: str
    espacio: str = Field(description="Id del espacio; la URL completa (con su clave) nunca se devuelve")
    fecha_creacion: datetime


class EnvioIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    id_dashboard: int
    id_canal: int
    frecuencia: Frecuencia
    hora: time = Field(description="Hora local de la empresa (ZONA_HORARIA)")
    dias_semana: list[int] = Field(default_factory=list, description="0 = lunes … 6 = domingo (Diaria y Semanal)")
    dia_mes: int | None = Field(default=None, ge=1, le=31, description="Mensual; si el mes es más corto, el último día")
    activo: bool = True


class EnvioUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=100)
    id_dashboard: int | None = None
    id_canal: int | None = None
    frecuencia: Frecuencia | None = None
    hora: time | None = None
    dias_semana: list[int] | None = None
    dia_mes: int | None = Field(default=None, ge=1, le=31)
    activo: bool | None = None


class EnvioRead(BaseModel):
    id_envio: int
    nombre: str
    id_usuario: int
    usuario_nombre: str
    id_dashboard: int
    dashboard_nombre: str
    id_canal: int
    canal_nombre: str
    frecuencia: Frecuencia
    hora: time
    dias_semana: list[int]
    dia_mes: int | None
    activo: bool
    programa: str = Field(description="La programación en palabras, p. ej. «Lunes a viernes a las 08:00»")
    proximo_envio: datetime | None
    ultimo_envio: datetime | None
    ultimo_error: str | None


class EnvioAhora(BaseModel):
    """Envío inmediato de un dashboard completo (informe PDF), sin programarlo."""

    id_dashboard: int
    id_canal: int


class ResultadoEnvio(BaseModel):
    enviado: bool
    widgets: int
    error: str | None = None
    fecha: datetime
    enlace: str | None = Field(default=None, description="Enlace del informe PDF publicado")


class ResultadoEjecucion(BaseModel):
    revisados: int
    enviados: int
    fallidos: int
