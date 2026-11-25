"""Prompts de la IA editables

Las instrucciones de cada uso de la IA (p. ej. mejorar la redacción de una solicitud) viven en el código; el
Administrador puede reemplazarlas desde Configuración. Aquí se guardan solo las que cambió.

Revision ID: 0047
Revises: 0046
Create Date: 2026-11-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: Union[str, None] = "0046"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "prompt_ia",
        sa.Column("id_prompt", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("clave", sa.String(50), nullable=False, unique=True),
        sa.Column("instrucciones", sa.Text(), nullable=False),
        sa.Column("fecha_actualizacion", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "id_actualizado_por", sa.BigInteger(),
            sa.ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), nullable=True,
        ),
        sa.Column("actualizado_por_nombre", sa.String(150), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("prompt_ia")
