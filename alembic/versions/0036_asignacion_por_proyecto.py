"""Asignaciones por proyecto

Una persona se asigna al proyecto completo, no a cada etapa: se elimina `asignacion_recurso.id_etapa` y solo puede
haber una asignación por persona y proyecto. Las que una misma persona tenía en varias etapas se funden en la más
antigua, conservando sus roles distintos.

Revision ID: 0036
Revises: 0035
Create Date: 2026-10-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: Union[str, None] = "0035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE asignacion_recurso a SET perfil_requerido = g.roles
        FROM (
            SELECT min(id_asignacion) AS id, left(string_agg(DISTINCT perfil_requerido, ', '), 100) AS roles
            FROM asignacion_recurso GROUP BY id_usuario, id_proyecto
        ) g
        WHERE a.id_asignacion = g.id
        """
    )
    op.execute(
        """
        DELETE FROM asignacion_recurso d USING asignacion_recurso a
        WHERE d.id_usuario = a.id_usuario AND d.id_proyecto = a.id_proyecto AND d.id_asignacion > a.id_asignacion
        """
    )
    op.drop_constraint("uq_asignacion_usuario_etapa", "asignacion_recurso", type_="unique")
    op.drop_column("asignacion_recurso", "id_etapa")
    op.create_unique_constraint("uq_asignacion_usuario_proyecto", "asignacion_recurso", ["id_usuario", "id_proyecto"])


def downgrade() -> None:
    # La etapa original ya no se conoce: cada asignación vuelve a la primera etapa de su proyecto.
    op.drop_constraint("uq_asignacion_usuario_proyecto", "asignacion_recurso", type_="unique")
    op.add_column("asignacion_recurso", sa.Column(
        "id_etapa", sa.BigInteger(), sa.ForeignKey("etapa_proyecto.id_etapa", ondelete="CASCADE", onupdate="CASCADE"), nullable=True,
    ))
    op.execute(
        """
        UPDATE asignacion_recurso a SET id_etapa = (
            SELECT e.id_etapa FROM etapa_proyecto e WHERE e.id_proyecto = a.id_proyecto ORDER BY e.orden_secuencia LIMIT 1
        )
        """
    )
    op.execute("DELETE FROM asignacion_recurso WHERE id_etapa IS NULL")
    op.alter_column("asignacion_recurso", "id_etapa", nullable=False)
    op.create_index("ix_asignacion_recurso_id_etapa", "asignacion_recurso", ["id_etapa"])
    op.create_unique_constraint("uq_asignacion_usuario_etapa", "asignacion_recurso", ["id_usuario", "id_etapa"])
