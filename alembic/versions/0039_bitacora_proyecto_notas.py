"""Bitácora por proyecto y notas de proyecto

- `bitacora.id_proyecto`: cada entrada (del proyecto, de sus tareas, asignaciones, hitos…) queda ligada al proyecto,
  así se consulta su historial completo. Sin llave foránea: el rastro sobrevive aunque el proyecto se elimine.
- La bitácora es de solo inserción: un disparador rechaza borrar o reescribir entradas (solo se permite que
  `id_actor` / `id_usuario_afectado` pasen a NULL).
- `nota_proyecto`: notas libres de la PMO sobre el proyecto; sus altas, ediciones y bajas se asientan en la bitácora.

Revision ID: 0039
Revises: 0038
Create Date: 2026-11-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: Union[str, None] = "0038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("bitacora", sa.Column("id_proyecto", sa.BigInteger(), nullable=True))
    op.create_index("ix_bitacora_id_proyecto", "bitacora", ["id_proyecto", "fecha"])
    op.execute("UPDATE bitacora SET id_proyecto = id_entidad WHERE entidad = 'proyecto'")
    op.execute(
        "UPDATE bitacora b SET id_proyecto = t.id_proyecto FROM tarea t "
        "WHERE b.entidad = 'tarea' AND t.id_tarea = b.id_entidad AND t.id_proyecto IS NOT NULL"
    )
    op.execute(
        "UPDATE bitacora b SET id_proyecto = a.id_proyecto FROM asignacion_recurso a "
        "WHERE b.entidad = 'asignacion' AND a.id_asignacion = b.id_entidad"
    )

    op.execute("""
        CREATE FUNCTION bitacora_inmutable() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'La bitácora es de solo inserción: no se pueden borrar entradas';
            END IF;
            IF (NEW.id_bitacora, NEW.fecha, NEW.actor_nombre, NEW.entidad, NEW.id_entidad, NEW.id_proyecto,
                NEW.accion, NEW.resumen, NEW.cambios)
               IS DISTINCT FROM
               (OLD.id_bitacora, OLD.fecha, OLD.actor_nombre, OLD.entidad, OLD.id_entidad, OLD.id_proyecto,
                OLD.accion, OLD.resumen, OLD.cambios)
               OR (NEW.id_actor IS NOT NULL AND NEW.id_actor IS DISTINCT FROM OLD.id_actor)
               OR (NEW.id_usuario_afectado IS NOT NULL AND NEW.id_usuario_afectado IS DISTINCT FROM OLD.id_usuario_afectado)
            THEN
                RAISE EXCEPTION 'La bitácora es de solo inserción: no se pueden modificar entradas';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute(
        "CREATE TRIGGER bitacora_inmutable BEFORE UPDATE OR DELETE ON bitacora "
        "FOR EACH ROW EXECUTE FUNCTION bitacora_inmutable()"
    )
    # Borrar a una persona no debe llevarse el rastro: el afectado pasa a NULL en vez de borrar la entrada.
    op.drop_constraint("fk_bitacora_id_usuario_afectado_usuario", "bitacora", type_="foreignkey")
    op.create_foreign_key(
        "fk_bitacora_id_usuario_afectado_usuario", "bitacora", "usuario", ["id_usuario_afectado"], ["id_usuario"],
        ondelete="SET NULL", onupdate="CASCADE",
    )

    op.create_table(
        "nota_proyecto",
        sa.Column("id_nota", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("id_proyecto", sa.BigInteger(), sa.ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), nullable=False),
        sa.Column("id_autor", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), nullable=True),
        sa.Column("autor_nombre", sa.String(150), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("fijada", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("fecha_edicion", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_nota_proyecto_id_proyecto", "nota_proyecto", ["id_proyecto"])


def downgrade() -> None:
    op.drop_table("nota_proyecto")
    op.execute("DROP TRIGGER bitacora_inmutable ON bitacora")
    op.execute("DROP FUNCTION bitacora_inmutable()")
    op.drop_constraint("fk_bitacora_id_usuario_afectado_usuario", "bitacora", type_="foreignkey")
    op.create_foreign_key(
        "fk_bitacora_id_usuario_afectado_usuario", "bitacora", "usuario", ["id_usuario_afectado"], ["id_usuario"],
        ondelete="CASCADE", onupdate="CASCADE",
    )
    op.drop_index("ix_bitacora_id_proyecto", "bitacora")
    op.drop_column("bitacora", "id_proyecto")
