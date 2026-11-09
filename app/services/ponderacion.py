"""Pesos del avance de un proyecto (los usan el avance real, el esperado del semáforo y el valor ganado).

- Etapas: cada una pesa por sus horas estimadas; si alguna no tiene horas, todas pesan lo mismo (100 % / n).
- Tareas: dentro de su etapa, por sus horas asignadas. Las de 0 h (p. ej. las de un proveedor, que se pagan por
  contrato) toman el promedio de las demás de su etapa; si ninguna tiene horas, todas pesan lo mismo.
- Regla 0-50-100: una tarea pendiente aporta 0 %, una iniciada (en progreso o en revisión) el 50 % y una
  finalizada el 100 % de su peso. Así el avance no salta solo al cerrar tareas grandes.
- Una etapa sin tareas aporta su peso completo si ya se pasó y 0 % si es la actual o posterior.
- Grupo plano (las tareas generales de un conjunto, sin etapas que ponderar): cada tarea por sus horas, con la
  misma regla para las de 0 h; el grupo pesa sus horas frente a las presupuestadas de los subproyectos.
"""
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.models.enums import EstadoTarea

CIEN = Decimal(100)
CERO = Decimal(0)
INICIADAS = frozenset({EstadoTarea.EN_PROGRESO.value, EstadoTarea.EN_REVISION.value})


@dataclass(frozen=True)
class TareaPeso:
    id_tarea: int
    orden_etapa: int
    horas: Decimal
    estado: str


def credito(estado: str) -> Decimal:
    """Fracción del peso de una tarea que cuenta como avanzada (regla 0-50-100)."""
    if estado == EstadoTarea.FINALIZADO.value:
        return Decimal(1)
    return Decimal("0.5") if estado in INICIADAS else CERO


def pesos_etapas(etapas: Sequence[tuple[int, Decimal | None]]) -> dict[int, Decimal]:
    """(orden, horas estimadas) → orden: porcentaje del proyecto (suman 100)."""
    if not etapas:
        return {}
    horas = [h or CERO for _, h in etapas]
    if all(h > 0 for h in horas):
        total = sum(horas)
        return {orden: CIEN * h / total for (orden, _), h in zip(etapas, horas)}
    return {orden: CIEN / len(etapas) for orden, _ in etapas}


def pesos_tareas(tareas: Iterable[TareaPeso]) -> dict[int, Decimal]:
    """id_tarea → fracción de su etapa (suman 1 por etapa)."""
    por_etapa: dict[int, list[TareaPeso]] = defaultdict(list)
    for t in tareas:
        por_etapa[t.orden_etapa].append(t)
    pesos: dict[int, Decimal] = {}
    for lista in por_etapa.values():
        con_horas = [t.horas for t in lista if t.horas > 0]
        promedio = sum(con_horas) / len(con_horas) if con_horas else Decimal(1)
        crudos = {t.id_tarea: (t.horas if t.horas > 0 else promedio) for t in lista}
        total = sum(crudos.values())
        pesos.update({i: p / total for i, p in crudos.items()})
    return pesos


def horas_grupo(tareas: Sequence[TareaPeso]) -> Decimal:
    """Horas con que pesa un grupo plano: las de 0 h cuentan con el promedio de las demás; sin horas, 0."""
    con_horas = [t.horas for t in tareas if t.horas > 0]
    return sum(con_horas) / len(con_horas) * len(tareas) if con_horas else CERO


def avance_plano(tareas: Sequence[TareaPeso], estados: dict[int, str] | None = None) -> Decimal:
    """Avance (0–100) de un grupo de tareas sin etapas. `estados` como en `avance`."""
    if not tareas:
        return CERO
    pesos = pesos_tareas(TareaPeso(t.id_tarea, 0, t.horas, t.estado) for t in tareas)
    total = sum(
        (pesos[t.id_tarea] * credito(t.estado if estados is None else estados.get(t.id_tarea, EstadoTarea.PENDIENTE.value))
         for t in tareas),
        CERO,
    )
    return min(total * CIEN, CIEN).quantize(Decimal("0.01"))


def avance(
    etapas: Sequence[tuple[int, Decimal | None]], tareas: Sequence[TareaPeso], orden_actual: int,
    estados: dict[int, str] | None = None,
) -> Decimal:
    """Avance (0–100). `estados` evalúa otro momento (id_tarea → estado; las que falten, pendientes); por omisión,
    el estado actual de cada tarea."""
    w_etapa = pesos_etapas(etapas)
    w_tarea = pesos_tareas(tareas)
    con_tareas = {t.orden_etapa for t in tareas}
    total = CERO
    for t in tareas:
        estado = t.estado if estados is None else estados.get(t.id_tarea, EstadoTarea.PENDIENTE.value)
        total += w_etapa.get(t.orden_etapa, CERO) * w_tarea[t.id_tarea] * credito(estado)
    for orden, peso in w_etapa.items():
        if orden not in con_tareas and orden < orden_actual:
            total += peso
    return min(total, CIEN).quantize(Decimal("0.01"))
