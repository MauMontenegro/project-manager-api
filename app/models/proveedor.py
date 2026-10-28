"""Proveedores externos que participan en proyectos con un contrato de monto fijo.

- `proveedor`: catálogo (empresa proveedora). Sus personas no entran a la app: sus tareas las actualiza un
  supervisor interno, y sus recursos externos por horas (`usuario.id_proveedor`) le pertenecen.
- `contrato_proveedor`: el proveedor en un proyecto de primer nivel (uno normal o un conjunto), con su monto total.
  Sus tareas pueden vivir en cualquier parte de la familia del proyecto.
- `pago_proveedor`: el contrato se libera en pagos; cada uno puede quedar ligado al entregable cuya aprobación lo
  libera. El estado del pago se calcula (ver contrato_service), no se guarda."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.proyecto import CASCADE_CHILD

if TYPE_CHECKING:
    from app.models.operacion import HitoEntregable
    from app.models.organizacion import Usuario
    from app.models.proyecto import Proyecto


class Proveedor(Base):
    __tablename__ = "proveedor"

    id_proveedor: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String(150))
    contacto_nombre: Mapped[str | None] = mapped_column(String(150))
    contacto_correo: Mapped[str | None] = mapped_column(String(150))
    contacto_telefono: Mapped[str | None] = mapped_column(String(50))
    notas: Mapped[str | None] = mapped_column(Text)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    contratos: Mapped[list[ContratoProveedor]] = relationship(back_populates="proveedor")


Index("uq_proveedor_nombre", func.lower(Proveedor.nombre), unique=True)


class ContratoProveedor(Base):
    __tablename__ = "contrato_proveedor"
    __table_args__ = (
        UniqueConstraint("id_proyecto", "id_proveedor", name="uq_contrato_proveedor_proyecto_proveedor"),
        CheckConstraint("monto_total >= 0", name="monto_no_negativo"),
        CheckConstraint("fecha_fin IS NULL OR fecha_inicio IS NULL OR fecha_fin >= fecha_inicio", name="fechas_validas"),
    )

    id_contrato: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    id_proveedor: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proveedor.id_proveedor", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    numero_contrato: Mapped[str | None] = mapped_column(String(50))
    alcance: Mapped[str | None] = mapped_column(Text)
    # En pesos (MXN), como el resto de los costos de la app.
    monto_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    fecha_inicio: Mapped[date | None] = mapped_column(Date)
    fecha_fin: Mapped[date | None] = mapped_column(Date)
    # Persona de la DTI que administra el contrato y da seguimiento al proveedor.
    id_responsable: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    proyecto: Mapped[Proyecto] = relationship()
    proveedor: Mapped[Proveedor] = relationship(back_populates="contratos")
    responsable: Mapped[Usuario | None] = relationship()
    pagos: Mapped[list[PagoProveedor]] = relationship(
        back_populates="contrato",
        order_by=lambda: (PagoProveedor.fecha_programada.asc().nulls_last(), PagoProveedor.id_pago),
        **CASCADE_CHILD,
    )


class PagoProveedor(Base):
    __tablename__ = "pago_proveedor"
    __table_args__ = (
        CheckConstraint("monto > 0", name="monto_positivo"),
        CheckConstraint("referencia IS NULL OR fecha_pago IS NOT NULL", name="referencia_con_pago"),
    )

    id_pago: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_contrato: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("contrato_proveedor.id_contrato", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    concepto: Mapped[str] = mapped_column(String(200))
    monto: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    # Entregable cuya aprobación libera el pago. Sin él (p. ej. un anticipo), el pago está liberado desde el inicio.
    id_hito: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("hito_entregable.id_hito", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )
    fecha_programada: Mapped[date | None] = mapped_column(Date)
    fecha_pago: Mapped[date | None] = mapped_column(Date)
    # Factura, folio o referencia de la transferencia.
    referencia: Mapped[str | None] = mapped_column(String(100))
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    contrato: Mapped[ContratoProveedor] = relationship(back_populates="pagos")
    hito: Mapped[HitoEntregable | None] = relationship()
