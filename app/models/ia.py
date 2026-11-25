from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PromptIA(Base):
    """Instrucciones de un uso de la IA que el Administrador cambió. Sin fila, rige el texto original del código
    (`ia_service.PROMPTS`); restaurarlo borra la fila."""

    __tablename__ = "prompt_ia"

    id_prompt: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    clave: Mapped[str] = mapped_column(String(50), unique=True)
    instrucciones: Mapped[str] = mapped_column(Text)
    fecha_actualizacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    id_actualizado_por: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), nullable=True
    )
    actualizado_por_nombre: Mapped[str | None] = mapped_column(String(150), nullable=True)
