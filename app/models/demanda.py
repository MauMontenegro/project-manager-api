from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import ARRAY, BigInteger, CheckConstraint, Date, DateTime, Integer, ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import EstadoDemanda, TipoAvisoSolicitud, in_check

if TYPE_CHECKING:
    from app.models.organizacion import Area, Empresa, Usuario
    from app.models.proyecto import Proyecto


class TipoProyecto(Base):
    """Catálogo de Configuración: qué clase de proyecto pide una solicitud (sistema nuevo, mejora, integración...).
    Lo asigna quien la evalúa."""

    __tablename__ = "tipo_proyecto"

    id_tipo_proyecto: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(100), unique=True)


class SolicitudDemanda(Base):
    __tablename__ = "solicitud_demanda"
    __table_args__ = (
        in_check("estado_demanda", EstadoDemanda, "estado_demanda"),
        *(CheckConstraint(f"{c} IS NULL OR {c} BETWEEN 1 AND 5", name=f"{c}_valido")
          for c in ("valor_negocio", "urgencia", "riesgo_no_hacer", "alineacion_estrategica")),
    )

    id_solicitud: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_usuario_solicitante: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    id_empresa: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("empresa.id_empresa", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    id_area: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("area.id_area", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    titulo: Mapped[str] = mapped_column(String(200))
    descripcion_necesidad: Mapped[str] = mapped_column(Text)
    # Departamentos de la DTI que la atenderían y su tipo: los asigna quien la evalúa.
    departamentos: Mapped[list[str]] = mapped_column(ARRAY(String(50)), default=list, server_default="{}")
    id_tipo_proyecto: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tipo_proyecto.id_tipo_proyecto", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    # Ya no se captura: el esfuerzo se estima al planear el proyecto. Las anteriores lo conservan.
    horas_estimadas: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    fecha_deseada: Mapped[date | None] = mapped_column(Date)
    beneficio_anual_estimado: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    # Criterios de priorización (1 a 5); el puntaje ponderado se calcula (ver demanda_service).
    valor_negocio: Mapped[int | None] = mapped_column(Integer)
    urgencia: Mapped[int | None] = mapped_column(Integer)
    riesgo_no_hacer: Mapped[int | None] = mapped_column(Integer)
    alineacion_estrategica: Mapped[int | None] = mapped_column(Integer)
    notas_analisis: Mapped[str | None] = mapped_column(Text)
    fecha_solicitud: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    estado_demanda: Mapped[str] = mapped_column(String(50), default=EstadoDemanda.SOLICITADO.value, index=True)
    # Lo nombra quien la aprueba: recibe el aviso, arma el proyecto y queda como su líder.
    id_encargado: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )

    usuario_solicitante: Mapped[Usuario] = relationship(back_populates="solicitudes", foreign_keys=[id_usuario_solicitante])
    empresa: Mapped[Empresa] = relationship(back_populates="solicitudes")
    area: Mapped[Area] = relationship(back_populates="solicitudes")
    proyecto: Mapped[Proyecto | None] = relationship(back_populates="solicitud", uselist=False)


class AvisoSolicitud(Base):
    """Notificación (leída o no) de una solicitud: a cada evaluador, que hay una por evaluar (`Evaluar`); al
    solicitante, que la suya se aprobó o se rechazó."""

    __tablename__ = "aviso_solicitud"
    __table_args__ = (
        UniqueConstraint("id_solicitud", "id_usuario", "tipo", name="uq_aviso_solicitud_usuario"),
        in_check("tipo", TipoAvisoSolicitud, "tipo"),
    )

    id_aviso: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_solicitud: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("solicitud_demanda.id_solicitud", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    id_usuario: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    tipo: Mapped[str] = mapped_column(String(20), default=TipoAvisoSolicitud.EVALUAR.value, server_default=TipoAvisoSolicitud.EVALUAR.value)
    fecha: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    leida: Mapped[bool] = mapped_column(default=False, server_default="false")
    fecha_leida: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
