"""Pronóstico de fechas por ruta crítica (método CPM) sobre las dependencias de tareas, en días hábiles.

Se calcula sobre toda la familia del proyecto (un conjunto y sus subproyectos comparten dependencias):
- Duración de una tarea: días hábiles entre su inicio y su fecha límite vigentes (mínimo 1).
- Pase hacia adelante: una tarea no empieza antes de su inicio planeado ni antes del día hábil siguiente al fin
  proyectado de cada dependencia. Una pendiente cuyo inicio ya pasó empieza hoy; una iniciada termina, como pronto,
  hoy; una finalizada termina cuando se finalizó.
- Pase hacia atrás: holgura = cuánto puede moverse una tarea sin mover el fin de la familia. Las tareas abiertas con
  holgura 0 forman la ruta crítica.
- Fin proyectado de un proyecto: el mayor fin proyectado de sus tareas (en un conjunto, de toda la familia).
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.configuracion import ConfiguracionLaboral
from app.models.enums import EstadoTarea
from app.models.operacion import Tarea, TareaDependencia
from app.models.proyecto import Proyecto
from app.services import calendario, conjunto_service, configuracion_service


@dataclass(frozen=True)
class TareaPronostico:
    id_tarea: int
    id_proyecto: int
    titulo: str
    id_usuario: int
    estado: str
    inicio_plan: date
    fin_plan: date
    fin_base: date
    inicio_proyectado: date
    fin_proyectado: date
    holgura: int
    critica: bool
    # Días hábiles del fin proyectado contra la línea base de la tarea (positivo = atraso).
    atraso: int


@dataclass
class Pronostico:
    tareas: list[TareaPronostico] = field(default_factory=list)
    fin_familia: date | None = None
    fin_por_proyecto: dict[int, date] = field(default_factory=dict)

    def fin_de(self, proyecto: Proyecto) -> date | None:
        if proyecto.es_conjunto:
            return self.fin_familia
        return self.fin_por_proyecto.get(proyecto.id_proyecto)

    def ruta_critica(self, ids: set[int] | None = None) -> list[TareaPronostico]:
        return sorted(
            (t for t in self.tareas if t.critica and (ids is None or t.id_proyecto in ids)),
            key=lambda t: (t.inicio_proyectado, t.fin_proyectado),
        )


class _Habiles:
    """Días hábiles indexados para sumar y restar en enteros."""

    def __init__(self, config: ConfiguracionLaboral, desde: date, hasta: date):
        dias, d = [], desde
        while d <= hasta:
            if calendario.es_habil(config, d):
                dias.append(d)
            d += timedelta(days=1)
        self.dias = dias

    def desde(self, d: date) -> int:
        """Índice del primer día hábil ≥ d."""
        return min(bisect_left(self.dias, d), len(self.dias) - 1)

    def hasta(self, d: date) -> int:
        """Índice del último día hábil ≤ d."""
        return max(bisect_right(self.dias, d) - 1, 0)

    def fecha(self, i: int) -> date:
        return self.dias[max(0, min(i, len(self.dias) - 1))]


async def calcular(db: AsyncSession, proyecto: Proyecto, *, config: ConfiguracionLaboral | None = None, hoy: date | None = None) -> Pronostico:
    config = config or await configuracion_service.obtener(db)
    hoy = hoy or calendario.hoy()
    familia = await conjunto_service.ids_familia(db, proyecto)
    tareas = list(await db.scalars(select(Tarea).where(Tarea.id_proyecto.in_(familia), Tarea.id_recurrente.is_(None))))
    if not tareas:
        return Pronostico()
    ids = {t.id_tarea for t in tareas}
    deps: dict[int, list[int]] = {i: [] for i in ids}
    for origen, destino in await db.execute(
        select(TareaDependencia.id_tarea, TareaDependencia.id_dependencia).where(TareaDependencia.id_tarea.in_(ids))
    ):
        if destino in ids:
            deps[origen].append(destino)

    total_dias = sum((t.fecha_fin - t.fecha_inicio).days + 1 for t in tareas)
    minimo = min(min(t.fecha_inicio for t in tareas), hoy) - timedelta(days=14)
    maximo = max(max(t.fecha_fin for t in tareas), hoy) + timedelta(days=total_dias + 60)
    h = _Habiles(config, minimo, maximo)

    por_id = {t.id_tarea: t for t in tareas}
    duracion = {t.id_tarea: max(1, h.hasta(t.fecha_fin) - h.desde(t.fecha_inicio) + 1) for t in tareas}
    hoy_i = h.desde(hoy)

    # Orden topológico (las dependencias no forman ciclos: lo valida tarea_service).
    orden: list[int] = []
    visitadas: set[int] = set()

    def visitar(i: int) -> None:
        if i in visitadas:
            return
        visitadas.add(i)
        for d in deps[i]:
            visitar(d)
        orden.append(i)

    for i in sorted(ids):
        visitar(i)

    es, ef = {}, {}
    for i in orden:
        t = por_id[i]
        if t.estado == EstadoTarea.FINALIZADO.value:
            fin = calendario.fecha_local(t.fecha_finalizacion) if t.fecha_finalizacion else t.fecha_fin
            ef[i] = h.hasta(fin)
            es[i] = min(h.desde(t.fecha_inicio), ef[i])
            continue
        inicio = h.desde(t.fecha_inicio)
        for d in deps[i]:
            inicio = max(inicio, ef[d] + 1)
        if t.estado == EstadoTarea.PENDIENTE.value:
            inicio = max(inicio, hoy_i)
            es[i], ef[i] = inicio, inicio + duracion[i] - 1
        else:
            es[i] = inicio
            ef[i] = max(inicio + duracion[i] - 1, hoy_i)

    fin_familia = max(ef.values())
    sucesores: dict[int, list[int]] = {i: [] for i in ids}
    for i, ds in deps.items():
        for d in ds:
            sucesores[d].append(i)
    lf: dict[int, int] = {}
    for i in reversed(orden):
        lf[i] = min((lf[s] - duracion_restante(s, es, ef) for s in sucesores[i]), default=fin_familia)
        lf[i] = max(lf[i], ef[i]) if por_id[i].estado == EstadoTarea.FINALIZADO.value else lf[i]

    resultado = Pronostico(fin_familia=h.fecha(fin_familia))
    for i in orden:
        t = por_id[i]
        holgura = lf[i] - ef[i]
        abierta = t.estado != EstadoTarea.FINALIZADO.value
        base = t.fecha_fin_base or t.fecha_fin
        fin_proy = h.fecha(ef[i])
        resultado.tareas.append(TareaPronostico(
            id_tarea=i, id_proyecto=t.id_proyecto, titulo=t.titulo, id_usuario=t.id_usuario, estado=t.estado,
            inicio_plan=t.fecha_inicio, fin_plan=t.fecha_fin, fin_base=base, inicio_proyectado=h.fecha(es[i]),
            fin_proyectado=fin_proy, holgura=max(holgura, 0), critica=abierta and holgura <= 0,
            atraso=calendario.dias_habiles_entre(config, base, fin_proy),
        ))
        actual = resultado.fin_por_proyecto.get(t.id_proyecto)
        if actual is None or fin_proy > actual:
            resultado.fin_por_proyecto[t.id_proyecto] = fin_proy
    return resultado


def duracion_restante(i: int, es: dict[int, int], ef: dict[int, int]) -> int:
    """Días hábiles que ocupa la tarea en el pronóstico (de su inicio a su fin proyectados)."""
    return ef[i] - es[i] + 1
