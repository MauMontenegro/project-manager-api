"""Desfase de un proyecto contra su plan inicial, en días hábiles.

- Plan inicial (`fecha_plan_inicial`): cuándo terminaba la última tarea en la primera versión del plan (línea base v1).
  Un subproyecto toma sus tareas de la línea base v1 de su conjunto si no tiene una propia. Sin línea base
  (`plan_fijado` falso), la última tarea del plan actual: es provisional y se mueve con las tareas.
- Fin actual (`fecha_fin_esperada`): el cierre real si ya cerró; si no, el fin proyectado por la ruta crítica (atrasos,
  bloqueos y dependencias), nunca antes de hoy.
- Inicio de las tareas (`fecha_inicio_tareas`): cuándo empieza la primera tarea (en un conjunto, la primera de toda su
  familia). Sin tareas, nulo: el cronograma usa entonces la fecha de inicio del proyecto.
- `desfase_dias` = fin actual − plan inicial (positivo: tarde; negativo: ventaja). `desfase_aprobado_dias`: lo que ya se
  aceptó con cambios aprobados (comprometida actual − comprometida de la línea base v1).
- `desfase_comprometido_dias` = fin actual − fecha comprometida (la consolidada, en un conjunto). Nulo sin comprometida:
  las fechas del proyecto no limitan las tareas, marcan desde dónde se cuenta este desfase.
"""
from collections.abc import Iterable
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.control import LineaBaseProyecto
from app.models.enums import EstadoProyecto
from app.models.operacion import Tarea
from app.models.proyecto import Proyecto
from app.services import calendario, configuracion_service


def _fin_de_tareas(base: LineaBaseProyecto, id_proyecto: int, familia: bool) -> date | None:
    """Fin más tardío de las tareas de la foto: todas (el proyecto o el conjunto completo) o solo las de un subproyecto."""
    fines = [t["fin"] for t in base.detalle.get("tareas", []) if familia or t.get("id_proyecto") == id_proyecto]
    return date.fromisoformat(max(fines)) if fines else None


async def aplicar(db: AsyncSession, proyectos: Iterable[Proyecto]) -> None:
    """Agrega `fecha_inicio_tareas`, `fecha_plan_inicial`, `plan_fijado`, `fecha_fin_esperada`, `desfase_dias`,
    `desfase_comprometido_dias` y `desfase_aprobado_dias` a
    cada proyecto (y a los subproyectos de un conjunto, si están cargados)."""
    todos: list[Proyecto] = []
    for p in proyectos:
        todos.append(p)
        if p.es_conjunto and "subproyectos" in p.__dict__:
            todos.extend(p.subproyectos)
    if not todos:
        return
    ids = {p.id_proyecto for p in todos} | {p.id_proyecto_padre for p in todos if p.id_proyecto_padre}
    bases = {b.id_proyecto: b for b in await db.scalars(
        select(LineaBaseProyecto).where(LineaBaseProyecto.id_proyecto.in_(ids), LineaBaseProyecto.version == 1)
    )}
    sin_base = [p.id_proyecto for p in todos if p.id_proyecto not in bases and p.id_proyecto_padre not in bases]
    ultima_tarea = dict((await db.execute(
        select(Tarea.id_proyecto, func.max(Tarea.fecha_fin)).where(Tarea.id_proyecto.in_(sin_base)).group_by(Tarea.id_proyecto)
    )).all()) if sin_base else {}
    primera_tarea = dict((await db.execute(
        select(Tarea.id_proyecto, func.min(Tarea.fecha_inicio))
        .where(Tarea.id_proyecto.in_([p.id_proyecto for p in todos])).group_by(Tarea.id_proyecto)
    )).all())
    config = await configuracion_service.obtener(db)
    hoy = calendario.hoy()
    por_id = {p.id_proyecto: p for p in todos}

    for p in todos:
        propia, del_conjunto = bases.get(p.id_proyecto), bases.get(p.id_proyecto_padre) if p.id_proyecto_padre else None
        if propia is not None:
            plan, fijado = _fin_de_tareas(propia, p.id_proyecto, familia=True), True
        elif del_conjunto is not None:
            plan, fijado = _fin_de_tareas(del_conjunto, p.id_proyecto, familia=False), True
        else:
            plan, fijado = ultima_tarea.get(p.id_proyecto), False
            if p.es_conjunto and "subproyectos" in p.__dict__:  # un conjunto sin línea base: la última de su familia
                plan = max((d for d in [plan, *(ultima_tarea.get(h.id_proyecto) for h in p.subproyectos)] if d), default=None)

        if EstadoProyecto(p.estado_proyecto) in ESTADOS_FINALES:
            fin = p.fecha_real_cierre
        else:
            fin = p.fecha_proyectada or plan
            fin = max(fin, hoy) if fin else None

        # Lo aprobado se mide en quien tiene la línea base (en un subproyecto sin una propia, su conjunto).
        base = propia or del_conjunto
        dueno = p if propia is not None else por_id.get(p.id_proyecto_padre, p)
        actual = dueno.fecha_comprometida or dueno.fecha_tentativa
        p.fecha_inicio_tareas = primera_tarea.get(p.id_proyecto)
        if p.es_conjunto and "subproyectos" in p.__dict__:  # un conjunto empieza con la primera tarea de su familia
            p.fecha_inicio_tareas = min(
                (d for d in [p.fecha_inicio_tareas, *(primera_tarea.get(h.id_proyecto) for h in p.subproyectos)] if d), default=None
            )
        p.fecha_plan_inicial, p.plan_fijado, p.fecha_fin_esperada = plan, fijado, fin
        p.desfase_dias = calendario.dias_habiles_entre(config, plan, fin) if plan and fin else None
        p.desfase_comprometido_dias = (
            calendario.dias_habiles_entre(config, p.fecha_comprometida, fin) if p.fecha_comprometida and fin else None
        )
        p.desfase_aprobado_dias = (
            calendario.dias_habiles_entre(config, base.fecha_comprometida, actual)
            if base is not None and base.fecha_comprometida and actual else 0
        )
