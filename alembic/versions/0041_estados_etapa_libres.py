"""Estatus opcionales permitidos en todas las etapas

En Revisión, Pausado y Cancelado dejan de configurarse por etapa: se permiten en cualquier etapa de las plantillas
de departamento y de los proyectos que no son conjunto. Los fijos se conservan (Sin Iniciar en la primera, Activo,
Completado en la última); las etapas de conjuntos (ámbito «General») solo llevan los fijos y no cambian.

Revision ID: 0041
Revises: 0040
Create Date: 2026-11-03
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0041"
down_revision: Union[str, None] = "0040"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _estados(orden: str, total: str) -> str:
    """Expresión SQL con los estatus en el orden del enum."""
    return f"""
        (CASE WHEN {orden} = 1 THEN ARRAY['Sin Iniciar'] ELSE ARRAY[]::varchar[] END)
        || ARRAY['Activo', 'En Revisión', 'Pausado', 'Cancelado']::varchar[]
        || (CASE WHEN {orden} = {total} THEN ARRAY['Completado'] ELSE ARRAY[]::varchar[] END)
    """


def upgrade() -> None:
    op.execute(f"""
        UPDATE plantilla_etapa e SET estados_permitidos = {_estados('e.orden', 't.total')}
        FROM (SELECT id_plantilla_proyecto, max(orden) AS total FROM plantilla_etapa GROUP BY 1) t
        WHERE t.id_plantilla_proyecto = e.id_plantilla_proyecto AND e.departamento <> 'General'
    """)
    op.execute(f"""
        UPDATE etapa_proyecto e SET estados_permitidos = {_estados('e.orden_secuencia', 't.total')}
        FROM (SELECT id_proyecto, max(orden_secuencia) AS total FROM etapa_proyecto GROUP BY 1) t, proyecto p
        WHERE t.id_proyecto = e.id_proyecto AND p.id_proyecto = e.id_proyecto AND NOT p.es_conjunto
    """)


def downgrade() -> None:
    # Las restricciones anteriores por etapa no se pueden reconstruir; los estatus permitidos quedan como están.
    pass
