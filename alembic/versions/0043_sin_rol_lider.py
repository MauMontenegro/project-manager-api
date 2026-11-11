"""Sin rol de acceso Líder

Liderar es una asignación por proyecto (`proyecto.lider_id`, la hace el Gerente o el Director), no un rol: quienes
tenían el rol Líder pasan a Usuario y siguen gestionando los proyectos que lideran.

Revision ID: 0043
Revises: 0042
Create Date: 2026-11-10
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0043"
down_revision: Union[str, None] = "0042"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("rol", "usuario", type_="check")
    op.execute("UPDATE usuario SET rol = 'Usuario' WHERE rol = 'Líder'")
    op.create_check_constraint("rol", "usuario", "rol IN ('Administrador', 'Director', 'Gerente', 'Usuario')")


def downgrade() -> None:
    op.drop_constraint("rol", "usuario", type_="check")
    op.create_check_constraint("rol", "usuario", "rol IN ('Administrador', 'Director', 'Gerente', 'Líder', 'Usuario')")
