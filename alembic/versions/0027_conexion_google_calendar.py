"""Conexión con Google Calendar

- `conexion_calendario`: una por persona; correo de Google y refresh token cifrado (solo lectura de eventos).

Revision ID: 0027
Revises: 0026
Create Date: 2026-10-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "conexion_calendario",
        sa.Column("id_usuario", sa.BigInteger(), nullable=False),
        sa.Column("correo_google", sa.String(150), nullable=False),
        sa.Column("refresh_token_cifrado", sa.Text(), nullable=False),
        sa.Column("fecha_conexion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_usuario", name="pk_conexion_calendario"),
        sa.ForeignKeyConstraint(["id_usuario"], ["usuario.id_usuario"], name="fk_conexion_calendario_id_usuario_usuario",
                                ondelete="CASCADE", onupdate="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("conexion_calendario")
