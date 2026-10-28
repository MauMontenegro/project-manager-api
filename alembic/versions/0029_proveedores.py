"""Proveedores externos en proyectos

- `proveedor`: catálogo. Los recursos externos (`usuario.proveedor`, antes texto libre) pasan a apuntar a él.
- `contrato_proveedor`: el proveedor en un proyecto de primer nivel, con monto total y responsable interno.
- `pago_proveedor`: pagos en que se libera el contrato, ligados (opcional) al entregable que los libera.
- `tarea.id_proveedor`: tareas que realiza un proveedor (su responsable es el supervisor interno; sin horas).

Revision ID: 0029
Revises: 0028
Create Date: 2026-10-26
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CASCADE = {"ondelete": "CASCADE", "onupdate": "CASCADE"}
RESTRICT = {"ondelete": "RESTRICT", "onupdate": "CASCADE"}
SET_NULL = {"ondelete": "SET NULL", "onupdate": "CASCADE"}


def upgrade() -> None:
    op.create_table(
        "proveedor",
        sa.Column("id_proveedor", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("nombre", sa.String(150), nullable=False),
        sa.Column("contacto_nombre", sa.String(150), nullable=True),
        sa.Column("contacto_correo", sa.String(150), nullable=True),
        sa.Column("contacto_telefono", sa.String(50), nullable=True),
        sa.Column("notas", sa.Text(), nullable=True),
        sa.Column("activo", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_proveedor", name="pk_proveedor"),
    )
    op.create_index("uq_proveedor_nombre", "proveedor", [sa.text("lower(nombre)")], unique=True)

    op.create_table(
        "contrato_proveedor",
        sa.Column("id_contrato", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("id_proyecto", sa.BigInteger(), nullable=False),
        sa.Column("id_proveedor", sa.BigInteger(), nullable=False),
        sa.Column("numero_contrato", sa.String(50), nullable=True),
        sa.Column("alcance", sa.Text(), nullable=True),
        sa.Column("monto_total", sa.Numeric(14, 2), nullable=False),
        sa.Column("fecha_inicio", sa.Date(), nullable=True),
        sa.Column("fecha_fin", sa.Date(), nullable=True),
        sa.Column("id_responsable", sa.BigInteger(), nullable=True),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_contrato", name="pk_contrato_proveedor"),
        sa.ForeignKeyConstraint(["id_proyecto"], ["proyecto.id_proyecto"], name="fk_contrato_proveedor_id_proyecto_proyecto", **CASCADE),
        sa.ForeignKeyConstraint(["id_proveedor"], ["proveedor.id_proveedor"], name="fk_contrato_proveedor_id_proveedor_proveedor", **RESTRICT),
        sa.ForeignKeyConstraint(["id_responsable"], ["usuario.id_usuario"], name="fk_contrato_proveedor_id_responsable_usuario", **SET_NULL),
        sa.UniqueConstraint("id_proyecto", "id_proveedor", name="uq_contrato_proveedor_proyecto_proveedor"),
        sa.CheckConstraint("monto_total >= 0", name="monto_no_negativo"),
        sa.CheckConstraint("fecha_fin IS NULL OR fecha_inicio IS NULL OR fecha_fin >= fecha_inicio", name="fechas_validas"),
    )
    for col in ("id_proyecto", "id_proveedor", "id_responsable"):
        op.create_index(f"ix_contrato_proveedor_{col}", "contrato_proveedor", [col])

    op.create_table(
        "pago_proveedor",
        sa.Column("id_pago", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("id_contrato", sa.BigInteger(), nullable=False),
        sa.Column("concepto", sa.String(200), nullable=False),
        sa.Column("monto", sa.Numeric(14, 2), nullable=False),
        sa.Column("id_hito", sa.BigInteger(), nullable=True),
        sa.Column("fecha_programada", sa.Date(), nullable=True),
        sa.Column("fecha_pago", sa.Date(), nullable=True),
        sa.Column("referencia", sa.String(100), nullable=True),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_pago", name="pk_pago_proveedor"),
        sa.ForeignKeyConstraint(["id_contrato"], ["contrato_proveedor.id_contrato"],
                                name="fk_pago_proveedor_id_contrato_contrato_proveedor", **CASCADE),
        sa.ForeignKeyConstraint(["id_hito"], ["hito_entregable.id_hito"], name="fk_pago_proveedor_id_hito_hito_entregable", **SET_NULL),
        sa.CheckConstraint("monto > 0", name="monto_positivo"),
        sa.CheckConstraint("referencia IS NULL OR fecha_pago IS NOT NULL", name="referencia_con_pago"),
    )
    op.create_index("ix_pago_proveedor_id_contrato", "pago_proveedor", ["id_contrato"])
    op.create_index("ix_pago_proveedor_id_hito", "pago_proveedor", ["id_hito"])

    op.add_column("tarea", sa.Column("id_proveedor", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_tarea_id_proveedor_proveedor", "tarea", "proveedor", ["id_proveedor"], ["id_proveedor"], **RESTRICT)
    op.create_index("ix_tarea_id_proveedor", "tarea", ["id_proveedor"])
    op.create_check_constraint(
        "proveedor_valido", "tarea",
        "id_proveedor IS NULL OR (id_proyecto IS NOT NULL AND horas_asignadas = 0 AND horas_reales IS NULL)",
    )

    # Recursos externos: el texto libre del proveedor pasa al catálogo (un proveedor por nombre, sin distinguir mayúsculas).
    op.add_column("usuario", sa.Column("id_proveedor", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_usuario_id_proveedor_proveedor", "usuario", "proveedor", ["id_proveedor"], ["id_proveedor"], **RESTRICT)
    op.create_index("ix_usuario_id_proveedor", "usuario", ["id_proveedor"])
    op.execute("""
        INSERT INTO proveedor (nombre)
        SELECT DISTINCT ON (lower(btrim(proveedor))) btrim(proveedor) FROM usuario
        WHERE proveedor IS NOT NULL AND btrim(proveedor) <> ''
        ORDER BY lower(btrim(proveedor)), btrim(proveedor)
    """)
    op.execute("""
        UPDATE usuario u SET id_proveedor = p.id_proveedor FROM proveedor p
        WHERE u.proveedor IS NOT NULL AND lower(btrim(u.proveedor)) = lower(p.nombre)
    """)
    op.drop_column("usuario", "proveedor")


def downgrade() -> None:
    op.add_column("usuario", sa.Column("proveedor", sa.String(150), nullable=True))
    op.execute("UPDATE usuario u SET proveedor = p.nombre FROM proveedor p WHERE u.id_proveedor = p.id_proveedor")
    op.drop_index("ix_usuario_id_proveedor", "usuario")
    op.drop_constraint("fk_usuario_id_proveedor_proveedor", "usuario", type_="foreignkey")
    op.drop_column("usuario", "id_proveedor")

    op.drop_constraint("proveedor_valido", "tarea", type_="check")
    op.drop_index("ix_tarea_id_proveedor", "tarea")
    op.drop_constraint("fk_tarea_id_proveedor_proveedor", "tarea", type_="foreignkey")
    op.drop_column("tarea", "id_proveedor")

    op.drop_table("pago_proveedor")
    op.drop_table("contrato_proveedor")
    op.drop_index("uq_proveedor_nombre", "proveedor")
    op.drop_table("proveedor")
