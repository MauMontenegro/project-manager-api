"""Configuración propia de cada departamento de la DTI: plantillas de proyecto (sus fases) y catálogo de etiquetas."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Table, Text, func, text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import AmbitoPlantilla, DepartamentoProyecto, in_check


class PlantillaProyecto(Base):
    """Plantilla de fases de un departamento (p. ej. «Implementación de ERP», «Mejora ágil») o del ámbito «General»
    (la del proyecto conjunto). Cada ámbito tiene una base, la que se usa si no se elige otra. Un
    proyecto copia las etapas de la plantilla al crearse: editarla o borrarla después no lo afecta."""

    __tablename__ = "plantilla_proyecto"
    __table_args__ = (
        in_check("departamento", AmbitoPlantilla, "departamento"),
        Index("uq_plantilla_proyecto_base", "departamento", unique=True, postgresql_where=text("es_base")),
    )

    id_plantilla_proyecto: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    departamento: Mapped[str] = mapped_column(String(50), index=True)
    nombre: Mapped[str] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(Text)
    es_base: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    etapas: Mapped[list[PlantillaEtapa]] = relationship(
        back_populates="plantilla", order_by="PlantillaEtapa.orden", cascade="all, delete-orphan", passive_deletes=True,
    )


class PlantillaEtapa(Base):
    """Fase de una plantilla de proyecto; se copia a cada proyecto que se crea con esa plantilla."""

    __tablename__ = "plantilla_etapa"
    __table_args__ = (
        in_check("departamento", AmbitoPlantilla, "departamento"),
        CheckConstraint("orden > 0", name="orden_positivo"),
        Index("uq_plantilla_etapa_plantilla_orden", "id_plantilla_proyecto", "orden", unique=True),
    )

    id_plantilla: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_plantilla_proyecto: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("plantilla_proyecto.id_plantilla_proyecto", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    # Igual al de su plantilla (se conserva para filtrar y validar sin unir).
    departamento: Mapped[str] = mapped_column(String(50))
    orden: Mapped[int] = mapped_column(Integer)
    nombre: Mapped[str] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(Text)
    estados_permitidos: Mapped[list[str]] = mapped_column(ARRAY(String(50)))

    plantilla: Mapped[PlantillaProyecto] = relationship(back_populates="etapas")


class Etiqueta(Base):
    """Tipo de proyecto. Cada departamento administra su catálogo."""

    __tablename__ = "etiqueta"
    __table_args__ = (
        in_check("departamento", DepartamentoProyecto, "departamento"),
        CheckConstraint("color ~ '^#[0-9a-fA-F]{6}$'", name="color_hex"),
    )

    id_etiqueta: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    departamento: Mapped[str] = mapped_column(String(50), index=True)
    nombre: Mapped[str] = mapped_column(String(60))
    color: Mapped[str] = mapped_column(String(7))


# Nombres únicos sin distinguir mayúsculas dentro de cada departamento.
Index("uq_plantilla_proyecto_departamento_nombre", PlantillaProyecto.departamento, func.lower(PlantillaProyecto.nombre), unique=True)
Index("uq_plantilla_etapa_plantilla_nombre", PlantillaEtapa.id_plantilla_proyecto, func.lower(PlantillaEtapa.nombre), unique=True)
Index("uq_etiqueta_departamento_nombre", Etiqueta.departamento, func.lower(Etiqueta.nombre), unique=True)

proyecto_etiqueta = Table(
    "proyecto_etiqueta",
    Base.metadata,
    Column(
        "id_proyecto", BigInteger, ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True,
    ),
    Column(
        "id_etiqueta", BigInteger, ForeignKey("etiqueta.id_etiqueta", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True, index=True,
    ),
)
