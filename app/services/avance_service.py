"""Avance del proyecto calculado a partir de las tareas (pesos y regla 0-50-100 en `ponderacion`).

- Las etapas pesan por sus horas estimadas y las tareas por sus horas asignadas.
- Un proyecto `Completado` está al 100 %.
- Avance automático (solo ante cambios en tareas): cuando todas las tareas de la etapa actual
  están finalizadas, el proyecto pasa a la siguiente etapa como `Activo`; en la última etapa
  queda `Completado`. Además, un proyecto `Sin Iniciar` pasa a `Activo` en cuanto una tarea se mueve.
"""
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.enums import EstadoProyecto, EstadoTarea
from app.models.operacion import EtapaProyecto, Tarea
from app.models.proyecto import Proyecto
from app.services import conjunto_service, ponderacion, semaforo_service

CIEN = Decimal("100.00")


def sincronizar_etapas(etapas: Iterable[EtapaProyecto], orden_actual: int, estado: EstadoProyecto) -> None:
    """Anteriores `Completado`, la actual con el estatus del proyecto y las posteriores `Sin Iniciar`."""
    for etapa in etapas:
        if etapa.orden_secuencia < orden_actual:
            etapa.estado_etapa = EstadoProyecto.COMPLETADO.value
        elif etapa.orden_secuencia == orden_actual:
            etapa.estado_etapa = estado.value
        else:
            etapa.estado_etapa = EstadoProyecto.SIN_INICIAR.value


def calcular_avance(
    etapas: Sequence[EtapaProyecto], tareas: Sequence[ponderacion.TareaPeso], orden_actual: int, estado: EstadoProyecto
) -> Decimal:
    if estado == EstadoProyecto.COMPLETADO:
        return CIEN
    return ponderacion.avance([(e.orden_secuencia, e.horas_estimadas) for e in etapas], tareas, orden_actual)


async def tareas_ponderables(db: AsyncSession, ids_proyectos: Iterable[int]) -> list[tuple[int, ponderacion.TareaPeso]]:
    """(id_proyecto, tarea) de las tareas con etapa de esos proyectos."""
    filas = await db.execute(
        select(Tarea.id_proyecto, Tarea.id_tarea, EtapaProyecto.orden_secuencia, Tarea.horas_asignadas, Tarea.estado)
        .join(EtapaProyecto, EtapaProyecto.id_etapa == Tarea.id_etapa)
        .where(Tarea.id_proyecto.in_(list(ids_proyectos)))
    )
    return [(p, ponderacion.TareaPeso(i, o, h, e)) for p, i, o, h, e in filas]


async def recalcular(db: AsyncSession, proyecto: Proyecto, *, por_tareas: bool) -> None:
    """Recalcula avance, etapa (si `por_tareas`) y semáforo. No confirma la transacción.

    `por_tareas=False` se usa en los cambios manuales de ciclo: así regresar a una etapa con todas sus
    tareas finalizadas no hace que el proyecto vuelva a avanzar solo."""
    await db.flush()
    if proyecto.es_conjunto:  # su avance se consolida de los subproyectos y su etapa la mueve el líder
        return
    etapas = list(await db.scalars(
        select(EtapaProyecto).where(EtapaProyecto.id_proyecto == proyecto.id_proyecto).order_by(EtapaProyecto.orden_secuencia)
    ))
    if not etapas:
        return
    tareas = [t for _, t in await tareas_ponderables(db, [proyecto.id_proyecto])]
    conteos: dict[int, tuple[int, int]] = {}
    for t in tareas:
        total, fin = conteos.get(t.orden_etapa, (0, 0))
        conteos[t.orden_etapa] = (total + 1, fin + (t.estado == EstadoTarea.FINALIZADO.value))
    estado = EstadoProyecto(proyecto.estado_proyecto)
    orden = next((e.orden_secuencia for e in etapas if e.nombre_etapa == proyecto.etapa_actual), etapas[0].orden_secuencia)
    ordenes = [e.orden_secuencia for e in etapas]

    if por_tareas and estado not in ESTADOS_FINALES:
        if estado == EstadoProyecto.SIN_INICIAR:
            tareas_movidas = await db.scalar(
                select(func.count()).where(
                    Tarea.id_proyecto == proyecto.id_proyecto, Tarea.estado != EstadoTarea.PENDIENTE.value
                )
            )
            if tareas_movidas:
                estado = EstadoProyecto.ACTIVO
        while True:
            total, finalizadas = conteos.get(orden, (0, 0))
            if not total or finalizadas < total:
                break
            if orden == ordenes[-1]:
                estado = EstadoProyecto.COMPLETADO
                proyecto.fecha_real_cierre = date.today()
                break
            orden, estado = ordenes[ordenes.index(orden) + 1], EstadoProyecto.ACTIVO

    proyecto.etapa_actual = next(e.nombre_etapa for e in etapas if e.orden_secuencia == orden)
    proyecto.estado_proyecto = estado.value
    proyecto.porcentaje_avance = calcular_avance(etapas, tareas, orden, estado)

    sincronizar_etapas(etapas, orden, estado)
    await semaforo_service.evaluar(db, proyecto, etapas)
    await conjunto_service.consolidar_padre_de(db, proyecto)
