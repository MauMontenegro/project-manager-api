"""Gráficas guardadas con los nuevos nombres de estatus del proyecto

0053 renombró «Sin Iniciar», «Activo» y «Completado»; las gráficas de Reportes que filtran la fuente `proyectos` por
`estado` guardaban los nombres viejos y se quedarían vacías sin avisar. Solo se tocan esas (el `estado` de otras
fuentes, como tareas, es otro catálogo).

Revision ID: 0054
Revises: 0053
Create Date: 2026-11-30
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: Union[str, None] = "0053"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CAMBIOS = {"Sin Iniciar": "Sin atender", "Activo": "En curso", "Completado": "Finalizado"}


def renombrar_widgets(widgets: list[dict], cambios: dict[str, str]) -> list[dict]:
    """Copia de los widgets con los estatus de proyecto renombrados en `consulta.filtros.estado`."""
    salida = []
    for w in widgets:
        consulta = w.get("consulta") or {}
        estados = (consulta.get("filtros") or {}).get("estado")
        if consulta.get("fuente") == "proyectos" and estados:
            filtros = {**consulta["filtros"], "estado": [cambios.get(e, e) for e in estados]}
            w = {**w, "consulta": {**consulta, "filtros": filtros}}
        salida.append(w)
    return salida


def _aplicar(cambios: dict[str, str]) -> None:
    conexion = op.get_bind()
    for id_dashboard, widgets in conexion.execute(sa.text("SELECT id_dashboard, widgets FROM dashboard_reporte")).all():
        nuevos = renombrar_widgets(widgets or [], cambios)
        if nuevos != (widgets or []):
            conexion.execute(
                sa.text("UPDATE dashboard_reporte SET widgets = CAST(:w AS jsonb) WHERE id_dashboard = :id"),
                {"w": json.dumps(nuevos, ensure_ascii=False), "id": id_dashboard},
            )


def upgrade() -> None:
    _aplicar(CAMBIOS)


def downgrade() -> None:
    _aplicar({v: k for k, v in CAMBIOS.items()})
