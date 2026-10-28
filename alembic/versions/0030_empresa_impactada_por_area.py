"""Empresas impactadas por área

Una empresa puede impactarse en varias de sus áreas dentro del mismo proyecto: la llave deja de ser
proyecto + empresa (`id_impacto` propio) y la unicidad pasa a proyecto + empresa + área.

Revision ID: 0030
Revises: 0029
Create Date: 2026-10-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: Union[str, None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLA = "proyecto_empresa_impactada"


def upgrade() -> None:
    op.drop_constraint("pk_proyecto_empresa_impactada", TABLA, type_="primary")
    op.add_column(TABLA, sa.Column("id_impacto", sa.BigInteger(), sa.Identity(always=False), nullable=False))
    op.create_primary_key("pk_proyecto_empresa_impactada", TABLA, ["id_impacto"])
    op.create_unique_constraint("uq_proyecto_empresa_impactada_area", TABLA, ["id_proyecto", "id_empresa", "id_area"])


def downgrade() -> None:
    # Vuelve a una fila por empresa: conserva la primera área de cada una.
    op.execute(
        f"DELETE FROM {TABLA} t USING {TABLA} o WHERE t.id_proyecto = o.id_proyecto"
        " AND t.id_empresa = o.id_empresa AND t.id_impacto > o.id_impacto"
    )
    op.drop_constraint("uq_proyecto_empresa_impactada_area", TABLA, type_="unique")
    op.drop_constraint("pk_proyecto_empresa_impactada", TABLA, type_="primary")
    op.drop_column(TABLA, "id_impacto")
    op.create_primary_key("pk_proyecto_empresa_impactada", TABLA, ["id_proyecto", "id_empresa"])
