"""Rol de acceso Director

El Director ve y gestiona toda la DTI, incluida la configuración (calendario, plantillas, catálogos); a diferencia
del Administrador, no otorga roles ni administra cuentas.

Revision ID: 0042
Revises: 0041
Create Date: 2026-11-10
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0042"
down_revision: Union[str, None] = "0041"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("rol", "usuario", type_="check")
    op.create_check_constraint("rol", "usuario", "rol IN ('Administrador', 'Director', 'Gerente', 'Líder', 'Usuario')")


def downgrade() -> None:
    op.drop_constraint("rol", "usuario", type_="check")
    op.execute("UPDATE usuario SET rol = 'Administrador' WHERE rol = 'Director'")
    op.create_check_constraint("rol", "usuario", "rol IN ('Administrador', 'Gerente', 'Líder', 'Usuario')")
