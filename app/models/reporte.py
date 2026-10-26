"""Dashboards de reportes: cada persona arma los suyos con widgets (métrica, gráfica y filtros) sobre el catálogo
de reporte_service. Una plantilla (`id_usuario` nulo) es el punto de partida que se copia; la administra el
Administrador. Los widgets solo describen la consulta: los datos se calculan siempre con el alcance de quien mira."""
from __future__ import annotations

from datetime import datetime, time
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, Time, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class DashboardReporte(Base):
    __tablename__ = "dashboard_reporte"

    id_dashboard: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # Dueño; nulo en las plantillas.
    id_usuario: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    nombre: Mapped[str] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(Text)
    # Lista de widgets: {id, titulo, tipo, ancho, consulta: {fuente, medidas, agrupar_por, serie, filtros, limite}}.
    widgets: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    # Filtros del dashboard que aplican a todos sus widgets: {departamento, id_equipo_trabajo, periodo}.
    filtros: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # El que se abre al entrar a Reportes (uno por persona).
    predeterminado: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Plantilla de la que se copió; con ella se puede restablecer.
    id_plantilla: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("dashboard_reporte.id_dashboard", ondelete="SET NULL", onupdate="CASCADE")
    )
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    fecha_actualizacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @property
    def es_plantilla(self) -> bool:
        return self.id_usuario is None


class CanalChat(Base):
    """Espacio de Google Chat al que se envían reportes, por su webhook entrante. La URL lleva la clave del
    webhook: no se expone completa. Los administra el Administrador; cualquiera con reportes puede usarlos."""

    __tablename__ = "canal_chat"

    id_canal: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(100))
    webhook_url: Mapped[str] = mapped_column(Text)
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EnvioReporte(Base):
    """Envío programado de un dashboard completo, como informe PDF, a un canal de Google Chat. Los datos se
    calculan con el alcance de su dueño en el momento de enviar."""

    __tablename__ = "envio_reporte"

    id_envio: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_usuario: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    id_dashboard: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("dashboard_reporte.id_dashboard", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    id_canal: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("canal_chat.id_canal", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    nombre: Mapped[str] = mapped_column(String(100))
    # Diaria (días hábiles o todos), Semanal (días de la semana) o Mensual (día del mes), a una hora local.
    frecuencia: Mapped[str] = mapped_column(String(20))
    hora: Mapped[time] = mapped_column(Time)
    # 0 = lunes … 6 = domingo. En la diaria, los días que aplica; en la semanal, los días de envío.
    dias_semana: Mapped[list[int]] = mapped_column(JSONB, default=list, server_default="[]")
    # 1–31; si el mes es más corto, el último día.
    dia_mes: Mapped[int | None] = mapped_column(Integer)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    proximo_envio: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    ultimo_envio: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_error: Mapped[str | None] = mapped_column(Text)
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InformeReporte(Base):
    """Informe PDF generado de un dashboard para compartirlo por enlace (Google Chat no acepta adjuntos por
    webhook). El `token` es el enlace: largo y aleatorio; vence en `expira` y entonces se borra."""

    __tablename__ = "informe_reporte"

    id_informe: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    id_dashboard: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("dashboard_reporte.id_dashboard", ondelete="SET NULL", onupdate="CASCADE")
    )
    nombre_archivo: Mapped[str] = mapped_column(String(200))
    contenido: Mapped[bytes] = mapped_column(LargeBinary)
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expira: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
