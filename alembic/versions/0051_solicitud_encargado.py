"""Encargado de la solicitud: aprobar ya no crea el proyecto

Al aprobar, quien evalúa nombra a un encargado (`id_encargado`) y la solicitud pasa a `Aprobada` («Por armar»). El
encargado recibe un aviso (`Asignada`) y arma el proyecto; entonces pasa a `En Ejecución`.

Revision ID: 0051
Revises: 0050
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0051"
down_revision: Union[str, None] = "0050"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ESTADOS = "'Borrador', 'Solicitado', 'En Análisis', 'En Ejecución', 'Rechazado', 'Retirada'"
AVISOS = "'Evaluar', 'Aprobada', 'Rechazada'"


def upgrade() -> None:
    op.add_column("solicitud_demanda", sa.Column("id_encargado", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_solicitud_demanda_id_encargado_usuario", "solicitud_demanda", "usuario", ["id_encargado"], ["id_usuario"],
        ondelete="SET NULL", onupdate="CASCADE",
    )
    op.create_index("ix_solicitud_demanda_id_encargado", "solicitud_demanda", ["id_encargado"])
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({ESTADOS}, 'Aprobada')")
    op.drop_constraint("tipo", "aviso_solicitud", type_="check")
    op.create_check_constraint("tipo", "aviso_solicitud", f"tipo IN ({AVISOS}, 'Asignada')")


def downgrade() -> None:
    op.execute("DELETE FROM aviso_solicitud WHERE tipo = 'Asignada'")
    op.drop_constraint("tipo", "aviso_solicitud", type_="check")
    op.create_check_constraint("tipo", "aviso_solicitud", f"tipo IN ({AVISOS})")
    op.execute("UPDATE solicitud_demanda SET estado_demanda = 'En Análisis' WHERE estado_demanda = 'Aprobada'")
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({ESTADOS})")
    op.drop_index("ix_solicitud_demanda_id_encargado", "solicitud_demanda")
    op.drop_constraint("fk_solicitud_demanda_id_encargado_usuario", "solicitud_demanda", type_="foreignkey")
    op.drop_column("solicitud_demanda", "id_encargado")
