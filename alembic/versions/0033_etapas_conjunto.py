"""Etapas propias del proyecto conjunto

El proyecto general (conjunto) tiene sus propias etapas, copiadas de una plantilla del ámbito «General», que su líder
avanza a mano. Su avance, estatus y semáforos se siguen consolidando de los subproyectos; las tareas generales pueden
ubicarse en una de sus etapas.

- `plantilla_proyecto` y `plantilla_etapa` aceptan el ámbito «General» (además de los tres departamentos) y se crea
  su plantilla base.
- Se quita de `ck_proyecto_conjunto_valido` la condición `etapa_actual IS NULL`.
- Cada conjunto existente recibe las etapas de la base General: `Sin Iniciar` en la primera, `Completado` en la
  última y los demás en «Ejecución».

Revision ID: 0033
Revises: 0032
Create Date: 2026-10-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: Union[str, None] = "0032"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEPTOS = "'Infraestructura', 'Procesos', 'Desarrollo de Software'"
AMBITOS = f"{DEPTOS}, 'General'"

ETAPAS_GENERALES = (
    ("Inicio", "Se autoriza el proyecto: objetivo, áreas participantes, Product Owner y business case.",
     ["Sin Iniciar", "Activo"]),
    ("Planeación", "Plan integrado: alcance por área, cronograma, dependencias entre áreas, presupuesto y riesgos.",
     ["Activo"]),
    ("Ejecución", "Las áreas ejecutan sus subproyectos; se coordinan dependencias y se reporta el estatus.",
     ["Activo"]),
    ("Integración y pruebas", "Se integran los entregables de las áreas y se validan de punta a punta con el usuario.",
     ["Activo"]),
    ("Cierre", "Arranque en producción, aceptación del Product Owner, lecciones aprendidas y cierre.",
     ["Activo", "Completado"]),
)
EJECUCION = 3


def _ambitos(valores: str) -> None:
    for tabla in ("plantilla_proyecto", "plantilla_etapa"):
        op.drop_constraint("departamento", tabla, type_="check")
        op.create_check_constraint("departamento", tabla, f"departamento IN ({valores})")


def upgrade() -> None:
    _ambitos(AMBITOS)
    op.drop_constraint("conjunto_valido", "proyecto", type_="check")
    op.create_check_constraint(
        "conjunto_valido", "proyecto", "NOT es_conjunto OR (departamento IS NULL AND id_proyecto_padre IS NULL)"
    )

    conn = op.get_bind()
    id_base = conn.execute(sa.text("""
        INSERT INTO plantilla_proyecto (departamento, nombre, descripcion, es_base)
        VALUES ('General', 'Base', 'Fases del proyecto general (conjunto)', true) RETURNING id_plantilla_proyecto
    """)).scalar_one()
    for orden, (nombre, descripcion, estados) in enumerate(ETAPAS_GENERALES, start=1):
        conn.execute(sa.text("""
            INSERT INTO plantilla_etapa (id_plantilla_proyecto, departamento, orden, nombre, descripcion, estados_permitidos)
            VALUES (:p, 'General', :o, :n, :d, :e)
        """), {"p": id_base, "o": orden, "n": nombre, "d": descripcion, "e": estados})

    total = len(ETAPAS_GENERALES)
    conn.execute(sa.text(f"""
        WITH c AS (
            SELECT id_proyecto, estado_proyecto,
                   CASE estado_proyecto WHEN 'Sin Iniciar' THEN 1 WHEN 'Completado' THEN {total} ELSE {EJECUCION} END AS orden
            FROM proyecto WHERE es_conjunto
        )
        INSERT INTO etapa_proyecto (id_proyecto, nombre_etapa, orden_secuencia, descripcion, estados_permitidos,
                                    horas_estimadas, horas_efectivas_reales, estado_etapa)
        SELECT c.id_proyecto, e.nombre, e.orden, e.descripcion, e.estados_permitidos, 0, 0,
               CASE WHEN e.orden < c.orden THEN 'Completado' WHEN e.orden = c.orden THEN c.estado_proyecto ELSE 'Sin Iniciar' END
        FROM c CROSS JOIN plantilla_etapa e WHERE e.id_plantilla_proyecto = :p
    """), {"p": id_base})
    conn.execute(sa.text(f"""
        UPDATE proyecto p SET id_plantilla_proyecto = :p, etapa_actual = e.nombre
        FROM plantilla_etapa e
        WHERE p.es_conjunto AND e.id_plantilla_proyecto = :p
          AND e.orden = CASE p.estado_proyecto WHEN 'Sin Iniciar' THEN 1 WHEN 'Completado' THEN {total} ELSE {EJECUCION} END
    """), {"p": id_base})


def downgrade() -> None:
    op.execute("UPDATE tarea t SET id_etapa = NULL FROM proyecto p WHERE p.id_proyecto = t.id_proyecto AND p.es_conjunto")
    op.execute("DELETE FROM etapa_proyecto e USING proyecto p WHERE p.id_proyecto = e.id_proyecto AND p.es_conjunto")
    op.execute("UPDATE proyecto SET etapa_actual = NULL, id_plantilla_proyecto = NULL WHERE es_conjunto")
    op.drop_constraint("conjunto_valido", "proyecto", type_="check")
    op.create_check_constraint(
        "conjunto_valido", "proyecto",
        "NOT es_conjunto OR (departamento IS NULL AND id_proyecto_padre IS NULL AND etapa_actual IS NULL)",
    )
    op.execute("DELETE FROM plantilla_proyecto WHERE departamento = 'General'")
    _ambitos(DEPTOS)
