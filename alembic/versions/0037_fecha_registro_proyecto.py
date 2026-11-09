"""Fecha de registro del proyecto

`fecha_registro` es el día en que se crea el proyecto; `fecha_inicio` pasa a ser el inicio real, que se fija al iniciarlo.
Sin un dato previo de creación, en los existentes el registro es lo más antiguo entre su inicio, su primera tarea y hoy.
Los que siguen `Sin Iniciar` pierden su inicio planeado; los ya en marcha sin inicio toman su registro.

Revision ID: 0037
Revises: 0036
Create Date: 2026-10-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: Union[str, None] = "0036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("proyecto", sa.Column("fecha_registro", sa.Date(), nullable=True))
    op.execute(
        """
        UPDATE proyecto p SET fecha_registro = LEAST(
            p.fecha_inicio, CURRENT_DATE,
            (SELECT min(t.fecha_creacion)::date FROM tarea t WHERE t.id_proyecto = p.id_proyecto)
        )
        """
    )
    op.alter_column("proyecto", "fecha_registro", nullable=False, server_default=sa.text("CURRENT_DATE"))
    op.execute("UPDATE proyecto SET fecha_inicio = NULL WHERE estado_proyecto = 'Sin Iniciar'")
    op.execute(
        "UPDATE proyecto SET fecha_inicio = fecha_registro WHERE fecha_inicio IS NULL AND estado_proyecto NOT IN ('Sin Iniciar', 'Cancelado')"
    )


def downgrade() -> None:
    op.execute("UPDATE proyecto SET fecha_inicio = fecha_registro WHERE fecha_inicio IS NULL")
    op.drop_column("proyecto", "fecha_registro")
