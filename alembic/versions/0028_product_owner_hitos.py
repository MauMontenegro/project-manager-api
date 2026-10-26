"""Product Owner del proyecto e hitos y entregables

- `proyecto`: Product Owner (valida los resultados, funge como cliente). Una persona del sistema (`product_owner_id`)
  o externa (nombre, correo y área de la empresa).
- `hito_entregable`: tipo (Hito / Entregable), del proyecto, de una etapa o de una tarea; evidencia y revisión del
  Product Owner. `Atrasado` deja de ser un estado (se calcula por fecha) y se agrega `Rechazado`.

Revision ID: 0028
Revises: 0027
Create Date: 2026-10-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: Union[str, None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

H = "hito_entregable"
SET_NULL = {"ondelete": "SET NULL", "onupdate": "CASCADE"}


def upgrade() -> None:
    op.add_column("proyecto", sa.Column("product_owner_id", sa.BigInteger(), nullable=True))
    op.add_column("proyecto", sa.Column("product_owner_nombre", sa.String(150), nullable=True))
    op.add_column("proyecto", sa.Column("product_owner_correo", sa.String(150), nullable=True))
    op.add_column("proyecto", sa.Column("product_owner_id_area", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_proyecto_product_owner_id_usuario", "proyecto", "usuario", ["product_owner_id"], ["id_usuario"], **SET_NULL)
    op.create_foreign_key("fk_proyecto_product_owner_id_area_area", "proyecto", "area", ["product_owner_id_area"], ["id_area"], **SET_NULL)
    op.create_index("ix_proyecto_product_owner_id", "proyecto", ["product_owner_id"])
    op.create_check_constraint(
        "product_owner_unico", "proyecto",
        "product_owner_id IS NULL OR (product_owner_nombre IS NULL AND product_owner_correo IS NULL AND product_owner_id_area IS NULL)",
    )

    op.add_column(H, sa.Column("tipo", sa.String(20), nullable=False, server_default="Entregable"))
    op.add_column(H, sa.Column("descripcion", sa.Text(), nullable=True))
    op.add_column(H, sa.Column("id_tarea", sa.BigInteger(), nullable=True))
    op.add_column(H, sa.Column("url_evidencia", sa.String(500), nullable=True))
    op.add_column(H, sa.Column("comentario_revision", sa.Text(), nullable=True))
    op.add_column(H, sa.Column("fecha_revision", sa.DateTime(timezone=True), nullable=True))
    op.add_column(H, sa.Column("id_revisado_por", sa.BigInteger(), nullable=True))
    op.add_column(H, sa.Column("revisado_por_nombre", sa.String(150), nullable=True))
    op.add_column(H, sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    op.create_foreign_key(f"fk_{H}_id_tarea_tarea", H, "tarea", ["id_tarea"], ["id_tarea"], ondelete="CASCADE", onupdate="CASCADE")
    op.create_foreign_key(f"fk_{H}_id_revisado_por_usuario", H, "usuario", ["id_revisado_por"], ["id_usuario"], **SET_NULL)
    op.create_index(f"ix_{H}_id_tarea", H, ["id_tarea"])
    op.alter_column(H, "id_etapa", nullable=True)
    op.alter_column(H, "fecha_comprometida", nullable=True)

    op.execute(f"UPDATE {H} SET estado_hito = 'Pendiente' WHERE estado_hito = 'Atrasado'")
    op.drop_constraint("estado_hito", H, type_="check")
    op.create_check_constraint("estado_hito", H, "estado_hito IN ('Pendiente', 'Entregado', 'Aprobado', 'Rechazado')")
    op.create_check_constraint("tipo", H, "tipo IN ('Hito', 'Entregable')")
    op.create_check_constraint("un_solo_ambito", H, "id_tarea IS NULL OR id_etapa IS NULL")
    op.create_check_constraint("hito_con_fecha", H, "tipo <> 'Hito' OR fecha_comprometida IS NOT NULL")


def downgrade() -> None:
    op.drop_constraint("hito_con_fecha", H, type_="check")
    op.drop_constraint("un_solo_ambito", H, type_="check")
    op.drop_constraint("tipo", H, type_="check")
    op.drop_constraint("estado_hito", H, type_="check")
    op.execute(f"UPDATE {H} SET estado_hito = 'Pendiente' WHERE estado_hito = 'Rechazado'")
    op.create_check_constraint("estado_hito", H, "estado_hito IN ('Pendiente', 'Entregado', 'Aprobado', 'Atrasado')")
    # Los de tarea o del proyecto no caben en el esquema anterior (etapa y fecha obligatorias).
    op.execute(f"DELETE FROM {H} WHERE id_etapa IS NULL OR fecha_comprometida IS NULL")
    op.alter_column(H, "fecha_comprometida", nullable=False)
    op.alter_column(H, "id_etapa", nullable=False)
    op.drop_index(f"ix_{H}_id_tarea", H)
    op.drop_constraint(f"fk_{H}_id_revisado_por_usuario", H, type_="foreignkey")
    op.drop_constraint(f"fk_{H}_id_tarea_tarea", H, type_="foreignkey")
    for col in ("fecha_creacion", "revisado_por_nombre", "id_revisado_por", "fecha_revision", "comentario_revision",
                "url_evidencia", "id_tarea", "descripcion", "tipo"):
        op.drop_column(H, col)

    op.drop_constraint("product_owner_unico", "proyecto", type_="check")
    op.drop_index("ix_proyecto_product_owner_id", "proyecto")
    op.drop_constraint("fk_proyecto_product_owner_id_area_area", "proyecto", type_="foreignkey")
    op.drop_constraint("fk_proyecto_product_owner_id_usuario", "proyecto", type_="foreignkey")
    for col in ("product_owner_id_area", "product_owner_correo", "product_owner_nombre", "product_owner_id"):
        op.drop_column("proyecto", col)
