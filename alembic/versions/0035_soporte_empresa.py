"""Soportes: empresa atendida

El soporte se asocia a una empresa del catálogo (`id_empresa`) y, opcional, a una de sus áreas (`id_area`), en lugar
del solicitante en texto libre. Los ya registrados toman la empresa de su área.

Revision ID: 0035
Revises: 0034
Create Date: 2026-10-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: Union[str, None] = "0034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tarea", sa.Column(
        "id_empresa", sa.BigInteger(), sa.ForeignKey("empresa.id_empresa", ondelete="SET NULL", onupdate="CASCADE"), nullable=True,
    ))
    op.create_index("ix_tarea_id_empresa", "tarea", ["id_empresa"])
    op.execute("UPDATE tarea t SET id_empresa = a.id_empresa FROM area a WHERE a.id_area = t.id_area")
    op.drop_column("tarea", "solicitante")


def downgrade() -> None:
    op.add_column("tarea", sa.Column("solicitante", sa.String(150), nullable=True))
    op.drop_index("ix_tarea_id_empresa", "tarea")
    op.drop_column("tarea", "id_empresa")
