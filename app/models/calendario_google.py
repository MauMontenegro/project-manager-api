"""Conexión de una persona con su Google Calendar (solo lectura), para mostrar su tiempo en reuniones en Mi perfil.
El refresh token se guarda cifrado con una clave derivada de SECRET_KEY; nadie más lo usa ni lo ve."""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ConexionCalendario(Base):
    __tablename__ = "conexion_calendario"

    id_usuario: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    correo_google: Mapped[str] = mapped_column(String(150))
    refresh_token_cifrado: Mapped[str] = mapped_column(Text)
    fecha_conexion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
