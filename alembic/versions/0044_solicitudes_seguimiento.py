"""Solicitudes: retiro, avisos de resolución y adjuntos

- `Retirada`: el solicitante retira su solicitud mientras nadie la ha tomado; ya no se borran (queda el rastro).
- `aviso_solicitud.tipo`: además del aviso a los evaluadores (`Evaluar`), el solicitante recibe uno al aprobarse o
  rechazarse la suya. `fecha` ordena la campana por cuándo ocurrió el aviso.
- `documento.id_solicitud`: adjuntos de la solicitud. Al aprobarla pasan al proyecto (`id_proyecto`), conservando
  la solicitud; un documento pertenece al menos a una de las dos.

Revision ID: 0044
Revises: 0043
Create Date: 2026-11-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: Union[str, None] = "0043"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ESTADOS = "'Solicitado', 'Analizado', 'Priorizado', 'Esperando Capacidad', 'Planeado', 'En Ejecución', 'Rechazado'"


def upgrade() -> None:
    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({ESTADOS}, 'Retirada')")

    op.add_column("aviso_solicitud", sa.Column("tipo", sa.String(20), nullable=False, server_default="Evaluar"))
    op.add_column("aviso_solicitud", sa.Column("fecha", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.execute(
        "UPDATE aviso_solicitud a SET fecha = s.fecha_solicitud FROM solicitud_demanda s WHERE s.id_solicitud = a.id_solicitud"
    )
    op.create_check_constraint("tipo", "aviso_solicitud", "tipo IN ('Evaluar', 'Aprobada', 'Rechazada')")
    op.drop_constraint("uq_aviso_solicitud_usuario", "aviso_solicitud", type_="unique")
    op.create_unique_constraint("uq_aviso_solicitud_usuario", "aviso_solicitud", ["id_solicitud", "id_usuario", "tipo"])

    op.alter_column("documento", "id_proyecto", nullable=True)
    op.add_column("documento", sa.Column(
        "id_solicitud", sa.BigInteger(),
        sa.ForeignKey("solicitud_demanda.id_solicitud", name="fk_documento_id_solicitud_solicitud_demanda",
                      ondelete="CASCADE", onupdate="CASCADE"),
    ))
    op.create_index("ix_documento_id_solicitud", "documento", ["id_solicitud"])
    op.create_check_constraint("con_contenedor", "documento", "id_proyecto IS NOT NULL OR id_solicitud IS NOT NULL")


def downgrade() -> None:
    op.drop_constraint("con_contenedor", "documento", type_="check")
    op.execute("DELETE FROM documento WHERE id_proyecto IS NULL")
    op.drop_index("ix_documento_id_solicitud", "documento")
    op.drop_column("documento", "id_solicitud")
    op.alter_column("documento", "id_proyecto", nullable=False)

    op.drop_constraint("uq_aviso_solicitud_usuario", "aviso_solicitud", type_="unique")
    op.execute("DELETE FROM aviso_solicitud WHERE tipo <> 'Evaluar'")
    op.create_unique_constraint("uq_aviso_solicitud_usuario", "aviso_solicitud", ["id_solicitud", "id_usuario"])
    op.drop_constraint("tipo", "aviso_solicitud", type_="check")
    op.drop_column("aviso_solicitud", "fecha")
    op.drop_column("aviso_solicitud", "tipo")

    op.drop_constraint("estado_demanda", "solicitud_demanda", type_="check")
    op.execute("UPDATE solicitud_demanda SET estado_demanda = 'Rechazado' WHERE estado_demanda = 'Retirada'")
    op.create_check_constraint("estado_demanda", "solicitud_demanda", f"estado_demanda IN ({ESTADOS})")
