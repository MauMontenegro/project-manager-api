"""Envíos de reportes a Google Chat

- `canal_chat`: espacios de Google Chat (webhook entrante) a los que se envían reportes.
- `envio_reporte`: envíos programados de un dashboard (todos o algunos widgets) a un canal, con su frecuencia,
  hora local, próximo envío y el resultado del último.

Revision ID: 0025
Revises: 0024
Create Date: 2026-10-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0025"
down_revision: Union[str, None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CASCADE = {"ondelete": "CASCADE", "onupdate": "CASCADE"}


def upgrade() -> None:
    op.create_table(
        "canal_chat",
        sa.Column("id_canal", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("nombre", sa.String(100), nullable=False),
        sa.Column("webhook_url", sa.Text(), nullable=False),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_canal", name="pk_canal_chat"),
    )
    op.create_table(
        "envio_reporte",
        sa.Column("id_envio", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("id_usuario", sa.BigInteger(), nullable=False),
        sa.Column("id_dashboard", sa.BigInteger(), nullable=False),
        sa.Column("id_canal", sa.BigInteger(), nullable=False),
        sa.Column("nombre", sa.String(100), nullable=False),
        sa.Column("widgets", JSONB(), server_default="[]", nullable=False),
        sa.Column("frecuencia", sa.String(20), nullable=False),
        sa.Column("hora", sa.Time(), nullable=False),
        sa.Column("dias_semana", JSONB(), server_default="[]", nullable=False),
        sa.Column("dia_mes", sa.Integer(), nullable=True),
        sa.Column("activo", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("proximo_envio", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_envio", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_error", sa.Text(), nullable=True),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_envio", name="pk_envio_reporte"),
        sa.ForeignKeyConstraint(["id_usuario"], ["usuario.id_usuario"], name="fk_envio_reporte_id_usuario_usuario", **CASCADE),
        sa.ForeignKeyConstraint(["id_dashboard"], ["dashboard_reporte.id_dashboard"],
                                name="fk_envio_reporte_id_dashboard_dashboard_reporte", **CASCADE),
        sa.ForeignKeyConstraint(["id_canal"], ["canal_chat.id_canal"], name="fk_envio_reporte_id_canal_canal_chat", **CASCADE),
        sa.CheckConstraint("frecuencia IN ('Diaria', 'Semanal', 'Mensual')", name="frecuencia"),
        sa.CheckConstraint("dia_mes IS NULL OR dia_mes BETWEEN 1 AND 31", name="dia_mes_valido"),
    )
    op.create_index("ix_envio_reporte_id_usuario", "envio_reporte", ["id_usuario"])
    op.create_index("ix_envio_reporte_id_dashboard", "envio_reporte", ["id_dashboard"])
    op.create_index("ix_envio_reporte_id_canal", "envio_reporte", ["id_canal"])
    op.create_index("ix_envio_reporte_proximo_envio", "envio_reporte", ["proximo_envio"])


def downgrade() -> None:
    op.drop_table("envio_reporte")
    op.drop_table("canal_chat")
