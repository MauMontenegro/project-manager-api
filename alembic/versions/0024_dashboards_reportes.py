"""Dashboards de reportes personalizables

- `dashboard_reporte`: dashboards de cada persona (`id_usuario`) y plantillas (`id_usuario` nulo) con sus widgets
  y filtros en JSONB. La plantilla inicial la crea reporte_service la primera vez que se consulta.

Revision ID: 0024
Revises: 0023
Create Date: 2026-10-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "dashboard_reporte",
        sa.Column("id_dashboard", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("id_usuario", sa.BigInteger(), nullable=True),
        sa.Column("nombre", sa.String(100), nullable=False),
        sa.Column("descripcion", sa.Text(), nullable=True),
        sa.Column("widgets", JSONB(), server_default="[]", nullable=False),
        sa.Column("filtros", JSONB(), server_default="{}", nullable=False),
        sa.Column("predeterminado", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("id_plantilla", sa.BigInteger(), nullable=True),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("fecha_actualizacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_dashboard", name="pk_dashboard_reporte"),
        sa.ForeignKeyConstraint(["id_usuario"], ["usuario.id_usuario"], name="fk_dashboard_reporte_id_usuario_usuario",
                                ondelete="CASCADE", onupdate="CASCADE"),
        sa.ForeignKeyConstraint(["id_plantilla"], ["dashboard_reporte.id_dashboard"],
                                name="fk_dashboard_reporte_id_plantilla_dashboard_reporte", ondelete="SET NULL", onupdate="CASCADE"),
    )
    op.create_index("ix_dashboard_reporte_id_usuario", "dashboard_reporte", ["id_usuario"])


def downgrade() -> None:
    op.drop_table("dashboard_reporte")
