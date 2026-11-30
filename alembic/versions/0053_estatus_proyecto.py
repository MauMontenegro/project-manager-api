"""Nuevos nombres de estatus del proyecto y de sus etapas

«Sin Iniciar» → «Sin atender», «Activo» → «En curso» y «Completado» → «Finalizado» (pedido del usuario). «En Revisión»,
«Pausado» y «Cancelado» se conservan. La bitácora pasada no se reescribe.

Revision ID: 0053
Revises: 0052
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0053"
down_revision: Union[str, None] = "0052"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CAMBIOS = (("Sin Iniciar", "Sin atender"), ("Activo", "En curso"), ("Completado", "Finalizado"))
CONSERVADOS = "'En Revisión', 'Pausado', 'Cancelado'"


def _renombrar(pares) -> None:
    for tabla, columna in (("proyecto", "estado_proyecto"), ("etapa_proyecto", "estado_etapa")):
        op.drop_constraint(columna, tabla, type_="check")
    for viejo, nuevo in pares:
        op.execute(f"UPDATE proyecto SET estado_proyecto = '{nuevo}' WHERE estado_proyecto = '{viejo}'")
        op.execute(f"UPDATE etapa_proyecto SET estado_etapa = '{nuevo}' WHERE estado_etapa = '{viejo}'")
        for tabla in ("etapa_proyecto", "plantilla_etapa"):
            op.execute(f"UPDATE {tabla} SET estados_permitidos = array_replace(estados_permitidos, '{viejo}', '{nuevo}')")
    valores = ", ".join(f"'{n}'" for _, n in pares)
    for tabla, columna in (("proyecto", "estado_proyecto"), ("etapa_proyecto", "estado_etapa")):
        op.create_check_constraint(columna, tabla, f"{columna} IN ({valores}, {CONSERVADOS})")


def upgrade() -> None:
    _renombrar(CAMBIOS)


def downgrade() -> None:
    _renombrar(tuple((n, v) for v, n in CAMBIOS))
