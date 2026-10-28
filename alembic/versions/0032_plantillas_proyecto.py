"""Plantillas de proyecto por departamento

Cada departamento puede tener varias plantillas de fases (una es la base). Las etapas de `plantilla_etapa` pasan a
pertenecer a una plantilla: las actuales de cada departamento forman su plantilla «Base». El proyecto guarda con qué
plantilla se creó (`proyecto.id_plantilla_proyecto`; nulo en los anteriores y en los conjuntos).

Revision ID: 0032
Revises: 0031
Create Date: 2026-10-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: Union[str, None] = "0031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEPTOS = "'Infraestructura', 'Procesos', 'Desarrollo de Software'"


def upgrade() -> None:
    op.create_table(
        "plantilla_proyecto",
        sa.Column("id_plantilla_proyecto", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("departamento", sa.String(50), nullable=False, index=True),
        sa.Column("nombre", sa.String(100), nullable=False),
        sa.Column("descripcion", sa.Text()),
        sa.Column("es_base", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(f"departamento IN ({DEPTOS})", name="departamento"),
    )
    op.create_index("uq_plantilla_proyecto_base", "plantilla_proyecto", ["departamento"], unique=True, postgresql_where=sa.text("es_base"))
    op.create_index("uq_plantilla_proyecto_departamento_nombre", "plantilla_proyecto", ["departamento", sa.text("lower(nombre)")], unique=True)

    op.execute("""
        INSERT INTO plantilla_proyecto (departamento, nombre, descripcion, es_base)
        SELECT DISTINCT departamento, 'Base', 'Fases estándar del departamento', true FROM plantilla_etapa
    """)
    op.add_column("plantilla_etapa", sa.Column(
        "id_plantilla_proyecto", sa.BigInteger(),
        sa.ForeignKey("plantilla_proyecto.id_plantilla_proyecto", ondelete="CASCADE", onupdate="CASCADE"), nullable=True,
    ))
    op.execute("""
        UPDATE plantilla_etapa e SET id_plantilla_proyecto = p.id_plantilla_proyecto
        FROM plantilla_proyecto p WHERE p.departamento = e.departamento AND p.es_base
    """)
    op.alter_column("plantilla_etapa", "id_plantilla_proyecto", nullable=False)
    op.create_index("ix_plantilla_etapa_id_plantilla_proyecto", "plantilla_etapa", ["id_plantilla_proyecto"])
    op.drop_index("uq_plantilla_etapa_departamento_orden", "plantilla_etapa")
    op.drop_index("uq_plantilla_etapa_departamento_nombre", "plantilla_etapa")
    op.create_index("uq_plantilla_etapa_plantilla_orden", "plantilla_etapa", ["id_plantilla_proyecto", "orden"], unique=True)
    op.create_index("uq_plantilla_etapa_plantilla_nombre", "plantilla_etapa", ["id_plantilla_proyecto", sa.text("lower(nombre)")], unique=True)

    op.add_column("proyecto", sa.Column(
        "id_plantilla_proyecto", sa.BigInteger(),
        sa.ForeignKey("plantilla_proyecto.id_plantilla_proyecto", ondelete="SET NULL", onupdate="CASCADE"), nullable=True,
    ))


def downgrade() -> None:
    op.drop_column("proyecto", "id_plantilla_proyecto")
    # Solo sobrevive la plantilla base de cada departamento.
    op.execute("DELETE FROM plantilla_etapa e USING plantilla_proyecto p WHERE p.id_plantilla_proyecto = e.id_plantilla_proyecto AND NOT p.es_base")
    op.drop_index("uq_plantilla_etapa_plantilla_nombre", "plantilla_etapa")
    op.drop_index("uq_plantilla_etapa_plantilla_orden", "plantilla_etapa")
    op.drop_index("ix_plantilla_etapa_id_plantilla_proyecto", "plantilla_etapa")
    op.drop_column("plantilla_etapa", "id_plantilla_proyecto")
    op.create_index("uq_plantilla_etapa_departamento_orden", "plantilla_etapa", ["departamento", "orden"], unique=True)
    op.create_index("uq_plantilla_etapa_departamento_nombre", "plantilla_etapa", ["departamento", sa.text("lower(nombre)")], unique=True)
    op.drop_table("plantilla_proyecto")
