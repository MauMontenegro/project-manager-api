from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import EstadoDocumento, in_check


class Documento(Base):
    """Archivo de un proyecto (opcionalmente de una de sus tareas o entregables) o adjunto de una solicitud, que al
    aprobarse pasa a su proyecto sin dejar la solicitud. El archivo vive en Cloud Storage (`ruta_objeto`); aquí, sus datos. Las versiones de un mismo documento comparten `id_grupo` (el id de la primera)."""

    __tablename__ = "documento"
    __table_args__ = (
        in_check("estado", EstadoDocumento, "estado"),
        CheckConstraint("tamano_bytes >= 0", name="tamano_no_negativo"),
        CheckConstraint("version > 0", name="version_positiva"),
        CheckConstraint("id_proyecto IS NOT NULL OR id_solicitud IS NOT NULL", name="con_contenedor"),
    )

    id_documento: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_grupo: Mapped[int | None] = mapped_column(BigInteger, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    id_proyecto: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    id_solicitud: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("solicitud_demanda.id_solicitud", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    # Si se borra la tarea o el entregable, el documento sigue en el proyecto.
    id_tarea: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tarea.id_tarea", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )
    id_hito: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("hito_entregable.id_hito", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )
    nombre: Mapped[str] = mapped_column(String(255))
    descripcion: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(150))
    tamano_bytes: Mapped[int] = mapped_column(BigInteger)
    ruta_objeto: Mapped[str] = mapped_column(String(500), unique=True)
    estado: Mapped[str] = mapped_column(String(20), default=EstadoDocumento.PENDIENTE.value)
    id_subido_por: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE")
    )
    subido_por_nombre: Mapped[str] = mapped_column(String(150))
    fecha_subida: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    id_eliminado_por: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE")
    )
    eliminado_por_nombre: Mapped[str | None] = mapped_column(String(150))
    fecha_eliminacion: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
