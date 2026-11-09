"""Avisos de solicitudes de proyecto

Al registrar una solicitud, cada Gerente y Administrador recibe un aviso en la campana; se cierra al resolverla.

Revision ID: 0038
Revises: 0037
Create Date: 2026-10-31
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: Union[str, None] = "0037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "aviso_solicitud",
        sa.Column("id_aviso", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("id_solicitud", sa.BigInteger(), sa.ForeignKey("solicitud_demanda.id_solicitud", ondelete="CASCADE", onupdate="CASCADE"), nullable=False),
        sa.Column("id_usuario", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", ondelete="CASCADE", onupdate="CASCADE"), nullable=False),
        sa.Column("leida", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("fecha_leida", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("id_solicitud", "id_usuario", name="uq_aviso_solicitud_usuario"),
    )
    op.create_index("ix_aviso_solicitud_id_solicitud", "aviso_solicitud", ["id_solicitud"])
    op.create_index("ix_aviso_solicitud_id_usuario", "aviso_solicitud", ["id_usuario"])


def downgrade() -> None:
    op.drop_table("aviso_solicitud")
