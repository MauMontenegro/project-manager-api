"""Documentos de proyectos, tareas y entregables

- `documento`: datos de cada archivo; el archivo vive en Cloud Storage (`ruta_objeto`, `proyectos/{id}/{uuid}`).
- Las versiones de un documento comparten `id_grupo` (el id de la primera versión).
- `Pendiente` mientras el navegador sube el archivo con la URL firmada; `Activo` al confirmarlo; `Eliminado` se
  conserva como rastro (el objeto se borra del bucket, que lo retiene según su política de borrado suave).

Revision ID: 0040
Revises: 0039
Create Date: 2026-11-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: Union[str, None] = "0039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "documento",
        sa.Column("id_documento", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("id_grupo", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("id_proyecto", sa.BigInteger(), sa.ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), nullable=False),
        sa.Column("id_tarea", sa.BigInteger(), sa.ForeignKey("tarea.id_tarea", ondelete="SET NULL", onupdate="CASCADE"), nullable=True),
        sa.Column("id_hito", sa.BigInteger(), sa.ForeignKey("hito_entregable.id_hito", ondelete="SET NULL", onupdate="CASCADE"), nullable=True),
        sa.Column("nombre", sa.String(255), nullable=False),
        sa.Column("descripcion", sa.Text(), nullable=True),
        sa.Column("content_type", sa.String(150), nullable=False),
        sa.Column("tamano_bytes", sa.BigInteger(), nullable=False),
        sa.Column("ruta_objeto", sa.String(500), nullable=False, unique=True),
        sa.Column("estado", sa.String(20), nullable=False, server_default="Pendiente"),
        sa.Column("id_subido_por", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), nullable=True),
        sa.Column("subido_por_nombre", sa.String(150), nullable=False),
        sa.Column("fecha_subida", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("id_eliminado_por", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), nullable=True),
        sa.Column("eliminado_por_nombre", sa.String(150), nullable=True),
        sa.Column("fecha_eliminacion", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("estado IN ('Pendiente', 'Activo', 'Eliminado')", name="estado"),
        sa.CheckConstraint("tamano_bytes >= 0", name="tamano_no_negativo"),
        sa.CheckConstraint("version > 0", name="version_positiva"),
    )
    op.create_index("ix_documento_id_proyecto", "documento", ["id_proyecto"])
    op.create_index("ix_documento_id_tarea", "documento", ["id_tarea"])
    op.create_index("ix_documento_id_hito", "documento", ["id_hito"])
    op.create_index("ix_documento_id_grupo", "documento", ["id_grupo"])


def downgrade() -> None:
    op.drop_table("documento")
