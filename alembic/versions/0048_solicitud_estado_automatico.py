"""Estado automático de las solicitudes

El estado ya no lo elige el evaluador: una solicitud enviada pasa a `En Análisis` cuando un Gerente, el Director o
un Administrador la abre. Desaparecen `Analizado`, `Priorizado`, `Esperando Capacidad` y `Planeado`, que se
asignaban a mano; las que estaban en alguno de ellos pasan a `En Análisis`.

Revision ID: 0048
Revises: 0047
Create Date: 2026-11-18
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0048"
down_revision: Union[str, None] = "0047"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ANTERIORES = "'Analizado', 'Priorizado', 'Esperando Capacidad', 'Planeado'"
COMUNES = "'Borrador', 'Solicitado', 'En Ejecución', 'Rechazado', 'Retirada'"


def upgrade() -> None:
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.execute(f"UPDATE solicitud_demanda SET estado_demanda = 'En Análisis' WHERE estado_demanda IN ({ANTERIORES})")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({COMUNES}, 'En Análisis')")


def downgrade() -> None:
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.execute("UPDATE solicitud_demanda SET estado_demanda = 'Analizado' WHERE estado_demanda = 'En Análisis'")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({COMUNES}, {ANTERIORES})")
