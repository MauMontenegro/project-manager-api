"""Solicitudes en borrador

Una solicitud nace como `Borrador`: solo la ve quien la registró, que puede editarla, adjuntarle archivos o
eliminarla. Al enviarla pasa a `Solicitado` y ya no la edita.

Revision ID: 0046
Revises: 0045
Create Date: 2026-11-11
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0046"
down_revision: Union[str, None] = "0045"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ESTADOS = "'Solicitado', 'Analizado', 'Priorizado', 'Esperando Capacidad', 'Planeado', 'En Ejecución', 'Rechazado', 'Retirada'"


def upgrade() -> None:
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ('Borrador', {ESTADOS})")


def downgrade() -> None:
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.execute("DELETE FROM solicitud_demanda WHERE estado_demanda = 'Borrador'")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({ESTADOS})")
