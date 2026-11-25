"""Solicitudes con varios departamentos DTI

Una solicitud puede atenderla más de un departamento (al aprobarla nace un proyecto conjunto). `departamento` pasa a
`departamentos` (arreglo); las horas estimadas siguen siendo un total y, para la capacidad, se reparten en partes
iguales entre sus departamentos.

Revision ID: 0045
Revises: 0044
Create Date: 2026-11-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045"
down_revision: Union[str, None] = "0044"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("solicitud_demanda", sa.Column("departamentos", postgresql.ARRAY(sa.String(50)), nullable=False, server_default="{}"))
    op.execute("UPDATE solicitud_demanda SET departamentos = ARRAY[departamento] WHERE departamento IS NOT NULL")
    op.drop_column("solicitud_demanda", "departamento")


def downgrade() -> None:
    op.add_column("solicitud_demanda", sa.Column("departamento", sa.String(50), nullable=True))
    op.execute("UPDATE solicitud_demanda SET departamento = departamentos[1]")
    op.create_index("ix_solicitud_demanda_departamento", "solicitud_demanda", ["departamento"])
    op.drop_column("solicitud_demanda", "departamentos")
