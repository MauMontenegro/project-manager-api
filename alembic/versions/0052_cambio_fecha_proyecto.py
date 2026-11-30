"""Historial de fechas del proyecto

Las fechas del proyecto ya no limitan las tareas; cada cambio de la tentativa o la comprometida queda en
`cambio_fecha_proyecto` con su motivo (obligatorio al mover una comprometida). Un cambio aprobado guarda su solicitud.

Revision ID: 0052
Revises: 0051
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: Union[str, None] = "0051"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cambio_fecha_proyecto",
        sa.Column("id_cambio_fecha", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("id_proyecto", sa.BigInteger(), sa.ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), nullable=False),
        sa.Column("campo", sa.String(30), nullable=False),
        sa.Column("fecha_anterior", sa.Date()),
        sa.Column("fecha_nueva", sa.Date()),
        sa.Column("motivo", sa.Text()),
        sa.Column("id_actor", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE")),
        sa.Column("actor_nombre", sa.String(150), nullable=False),
        sa.Column("fecha", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("id_solicitud_cambio", sa.BigInteger(), sa.ForeignKey("solicitud_cambio.id_cambio", ondelete="SET NULL", onupdate="CASCADE")),
        sa.CheckConstraint("campo IN ('fecha_tentativa', 'fecha_comprometida')", name="campo"),
    )
    op.create_index("ix_cambio_fecha_proyecto_id_proyecto", "cambio_fecha_proyecto", ["id_proyecto"])


def downgrade() -> None:
    op.drop_index("ix_cambio_fecha_proyecto_id_proyecto", "cambio_fecha_proyecto")
    op.drop_table("cambio_fecha_proyecto")
