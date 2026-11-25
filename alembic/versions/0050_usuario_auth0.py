"""Cuenta corporativa (Auth0) y número de empleado

Se entra con la cuenta de Auth0 de Petroil. `id_auth0` guarda el `sub` de la cuenta una vez ligada a la persona
(en su primer acceso, por correo o número de empleado); `numero_empleado` lo captura quien gestiona el equipo.

Revision ID: 0050
Revises: 0049
Create Date: 2026-11-25
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: Union[str, None] = "0049"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("usuario", sa.Column("id_auth0", sa.String(100), nullable=True))
    op.add_column("usuario", sa.Column("numero_empleado", sa.String(20), nullable=True))
    op.create_unique_constraint("uq_usuario_id_auth0", "usuario", ["id_auth0"])
    op.create_unique_constraint("uq_usuario_numero_empleado", "usuario", ["numero_empleado"])


def downgrade() -> None:
    op.drop_constraint("uq_usuario_numero_empleado", "usuario", type_="unique")
    op.drop_constraint("uq_usuario_id_auth0", "usuario", type_="unique")
    op.drop_column("usuario", "numero_empleado")
    op.drop_column("usuario", "id_auth0")
