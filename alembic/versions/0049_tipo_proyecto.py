"""Tipo de proyecto en las solicitudes

Catálogo `tipo_proyecto` (Configuración) con el que quien evalúa clasifica una solicitud; la solicitud guarda
`id_tipo_proyecto`. Nace con tipos de uso común que se pueden renombrar o eliminar. Las horas estimadas ya no se
capturan en el análisis (la columna se conserva con lo que ya tenía).

Revision ID: 0049
Revises: 0048
Create Date: 2026-11-18
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0049"
down_revision: Union[str, None] = "0048"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INICIALES = (
    "Sistema nuevo", "Mejora a un sistema existente", "Integración entre sistemas", "Automatización de procesos",
    "Infraestructura", "Reportes y analítica",
)


def upgrade() -> None:
    tabla = op.create_table(
        "tipo_proyecto",
        sa.Column("id_tipo_proyecto", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("nombre", sa.String(100), nullable=False, unique=True),
    )
    op.bulk_insert(tabla, [{"nombre": n} for n in INICIALES])
    op.add_column("solicitud_demanda", sa.Column("id_tipo_proyecto", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "solicitud_demanda_id_tipo_proyecto_fkey", "solicitud_demanda", "tipo_proyecto",
        ["id_tipo_proyecto"], ["id_tipo_proyecto"], ondelete="RESTRICT", onupdate="CASCADE",
    )
    op.create_index("ix_solicitud_demanda_id_tipo_proyecto", "solicitud_demanda", ["id_tipo_proyecto"])


def downgrade() -> None:
    op.drop_index("ix_solicitud_demanda_id_tipo_proyecto", table_name="solicitud_demanda")
    op.drop_constraint("solicitud_demanda_id_tipo_proyecto_fkey", "solicitud_demanda", type_="foreignkey")
    op.drop_column("solicitud_demanda", "id_tipo_proyecto")
    op.drop_table("tipo_proyecto")
