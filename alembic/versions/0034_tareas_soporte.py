"""Tareas de soporte

Eventos que no se pueden planear (incidentes, solicitudes al momento) y se registran cuando ocurren, con sus horas. Son
tareas de operación como las recurrentes (sin proyecto ni etapa), pero sin plantilla ni periodo: `soporte` las marca.
Guardan quién lo pidió (`solicitante`, texto libre) y, opcional, el área de la empresa (`id_area`).

Revision ID: 0034
Revises: 0033
Create Date: 2026-10-29
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: Union[str, None] = "0033"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROYECTO = "(NOT soporte AND id_recurrente IS NULL AND id_proyecto IS NOT NULL AND periodo IS NULL)"
RECURRENTE = "(NOT soporte AND id_recurrente IS NOT NULL AND id_proyecto IS NULL AND id_etapa IS NULL AND periodo IS NOT NULL)"
SOPORTE = "(soporte AND id_recurrente IS NULL AND id_proyecto IS NULL AND id_etapa IS NULL AND periodo IS NULL)"


def upgrade() -> None:
    op.add_column("tarea", sa.Column("soporte", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("tarea", sa.Column("solicitante", sa.String(150), nullable=True))
    op.add_column("tarea", sa.Column(
        "id_area", sa.BigInteger(), sa.ForeignKey("area.id_area", ondelete="SET NULL", onupdate="CASCADE"), nullable=True,
    ))
    op.create_index("ix_tarea_soporte", "tarea", ["soporte"], postgresql_where=sa.text("soporte"))
    op.drop_constraint("origen_valido", "tarea", type_="check")
    op.create_check_constraint("origen_valido", "tarea", f"{PROYECTO} OR {RECURRENTE} OR {SOPORTE}")


def downgrade() -> None:
    op.execute("DELETE FROM tarea WHERE soporte")
    op.drop_constraint("origen_valido", "tarea", type_="check")
    op.create_check_constraint(
        "origen_valido", "tarea",
        "(id_recurrente IS NULL AND id_proyecto IS NOT NULL AND periodo IS NULL)"
        " OR (id_recurrente IS NOT NULL AND id_proyecto IS NULL AND id_etapa IS NULL AND periodo IS NOT NULL)",
    )
    op.drop_index("ix_tarea_soporte", "tarea")
    op.drop_column("tarea", "id_area")
    op.drop_column("tarea", "solicitante")
    op.drop_column("tarea", "soporte")
