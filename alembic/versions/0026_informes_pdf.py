"""Informes PDF de dashboards

- `informe_reporte`: PDF generado de un dashboard, compartido por un enlace con token que vence.
- `envio_reporte.widgets` se elimina: los envíos son siempre del dashboard completo.

Revision ID: 0026
Revises: 0025
Create Date: 2026-10-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0026"
down_revision: Union[str, None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "informe_reporte",
        sa.Column("id_informe", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("token", sa.String(64), nullable=False),
        sa.Column("id_dashboard", sa.BigInteger(), nullable=True),
        sa.Column("nombre_archivo", sa.String(200), nullable=False),
        sa.Column("contenido", sa.LargeBinary(), nullable=False),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expira", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id_informe", name="pk_informe_reporte"),
        sa.UniqueConstraint("token", name="uq_informe_reporte_token"),
        sa.ForeignKeyConstraint(["id_dashboard"], ["dashboard_reporte.id_dashboard"],
                                name="fk_informe_reporte_id_dashboard_dashboard_reporte", ondelete="SET NULL", onupdate="CASCADE"),
    )
    op.create_index("ix_informe_reporte_expira", "informe_reporte", ["expira"])
    op.drop_column("envio_reporte", "widgets")


def downgrade() -> None:
    op.add_column("envio_reporte", sa.Column("widgets", JSONB(), server_default="[]", nullable=False))
    op.drop_table("informe_reporte")
