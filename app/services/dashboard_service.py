"""Dashboards de reportes: los de cada persona y las plantillas.

- Cada Gerente o Administrador tiene los suyos; la primera vez que entra se le copia la plantilla general.
- Las plantillas (`id_usuario` nulo) las ven todos y solo el Administrador o el Director las crean, editan o borran. La general
  (`PLANTILLA_DTI`) se crea sola si no hay ninguna.
- Un dashboard solo guarda la definición de sus widgets; los datos se calculan con el alcance de quien lo mira,
  así la misma plantilla muestra toda la DTI al Director y solo su departamento a cada Gerente.
"""
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.reporte import DashboardReporte
from app.schemas.reporte import DashboardIn, DashboardRead, Dashboards, DashboardUpdate, FiltrosDashboard, Widget
from app.services import reporte_service

MSG_PLANTILLA = "Solo el Administrador o el Director pueden modificar las plantillas"


def _w(id_: str, titulo: str, tipo: str, ancho: int, fuente: str, medidas: list[str], agrupar_por: str | None = None,
       serie: str | None = None, filtros: dict[str, list[str]] | None = None, limite: int = 12, descripcion: str | None = None) -> dict:
    return {
        "id": id_, "titulo": titulo, "descripcion": descripcion, "tipo": tipo, "ancho": ancho,
        "consulta": {"fuente": fuente, "medidas": medidas, "agrupar_por": agrupar_por, "serie": serie,
                     "filtros": filtros or {}, "limite": limite},
    }


ABIERTOS = {"situacion": ["Abierto"]}

PLANTILLA_DTI: dict[str, Any] = {
    "nombre": "Resumen DTI",
    "descripcion": "Estatus, salud y carga de la DTI por departamento. Cópiala y ajústala a lo que necesitas ver.",
    "filtros": {"periodo": "todo"},
    "widgets": [
        _w("kpi-abiertos", "Proyectos abiertos", "kpi", 3, "proyectos", ["abiertos"]),
        _w("kpi-riesgo", "Proyectos en riesgo", "kpi", 3, "proyectos", ["en_riesgo"], descripcion="Abiertos en amarillo o rojo"),
        _w("kpi-vencidas", "Tareas vencidas", "kpi", 3, "tareas", ["vencidas"]),
        _w("kpi-bloqueos", "Pausas abiertas", "kpi", 3, "bloqueos", ["abiertos"]),
        _w("salud-depto", "Salud por departamento", "apiladas", 6, "proyectos", ["proyectos"], "departamento", "semaforo",
           filtros=ABIERTOS, descripcion="Proyectos abiertos por semáforo"),
        _w("avance-depto", "Avance promedio por departamento", "barras", 6, "proyectos", ["avance_promedio"], "departamento",
           filtros=ABIERTOS),
        _w("carga-semana", "Utilización por semana", "linea", 6, "carga", ["utilizacion"], "semana", "departamento",
           descripcion="Horas asignadas a proyectos / disponibles"),
        _w("carga-persona", "Utilización por persona", "barras", 6, "carga", ["utilizacion"], "persona", limite=15,
           descripcion="Promedio de las próximas semanas"),
        _w("tareas-estado", "Tareas abiertas por situación", "apiladas", 6, "tareas", ["tareas"], "departamento", "situacion",
           filtros={"situacion": ["En plazo", "Vencida"]}),
        _w("bloqueos-causa", "Días en pausa por causa", "barras", 6, "bloqueos", ["dias"], "causa"),
        _w("proyectos-riesgo", "Proyectos en riesgo", "tabla", 12, "proyectos",
           ["avance_promedio", "horas_reales", "consumo_presupuesto", "bloqueos_abiertos"], "proyecto",
           filtros={**ABIERTOS, "semaforo": ["Amarillo", "Rojo"]}, limite=25),
        _w("cumplimiento-mes", "Entregas a tiempo por mes", "columnas", 12, "tareas", ["cumplimiento"], "mes_fin",
           filtros={"tipo": ["Proyecto"], "situacion": ["Finalizada"]}),
    ],
}


def _leer(d: DashboardReporte) -> DashboardRead:
    return DashboardRead(
        id_dashboard=d.id_dashboard, nombre=d.nombre, descripcion=d.descripcion, es_plantilla=d.es_plantilla,
        predeterminado=d.predeterminado, id_plantilla=d.id_plantilla, widgets=[Widget.model_validate(w) for w in d.widgets],
        filtros=FiltrosDashboard.model_validate(d.filtros or {}), fecha_actualizacion=d.fecha_actualizacion,
    )


def _validar_widgets(widgets: list[Widget]) -> list[dict]:
    ids = [w.id for w in widgets]
    if len(ids) != len(set(ids)):
        raise BusinessRuleError("Hay widgets con el mismo id")
    for w in widgets:
        c = w.consulta
        try:
            fuente = reporte_service.validar(c.fuente, c.medidas, c.agrupar_por, c.serie, c.filtros)
        except BusinessRuleError as exc:
            raise BusinessRuleError(f"Widget «{w.titulo}»: {exc.detail}") from exc
        if w.tipo in ("apiladas", "dona") and not fuente.medida(c.medidas[0]).aditiva:
            raise BusinessRuleError(f"Widget «{w.titulo}»: un promedio o porcentaje no se puede repartir en partes")
        if w.tipo != "kpi" and w.tipo != "tabla" and not c.agrupar_por:
            raise BusinessRuleError(f"Widget «{w.titulo}»: una gráfica necesita una dimensión para agrupar")
        if w.tipo == "apiladas" and not c.serie:
            raise BusinessRuleError(f"Widget «{w.titulo}»: las barras apiladas necesitan una serie")
    return [w.model_dump(mode="json") for w in widgets]


def _propio(actor: Actor) -> int:
    if actor.id_usuario is None:
        raise BusinessRuleError("Tu sesión no está ligada a una persona del Equipo: no puedes guardar dashboards propios")
    return actor.id_usuario


async def _plantillas(db: AsyncSession) -> list[DashboardReporte]:
    plantillas = list(await db.scalars(
        select(DashboardReporte).where(DashboardReporte.id_usuario.is_(None)).order_by(DashboardReporte.id_dashboard)
    ))
    if not plantillas:
        plantilla = DashboardReporte(id_usuario=None, **PLANTILLA_DTI)
        db.add(plantilla)
        await db.commit()
        plantillas = [plantilla]
    return plantillas


def _copia(origen: DashboardReporte, id_usuario: int, nombre: str | None = None, predeterminado: bool = False) -> DashboardReporte:
    return DashboardReporte(
        id_usuario=id_usuario, nombre=nombre or origen.nombre, descripcion=origen.descripcion,
        widgets=list(origen.widgets), filtros=dict(origen.filtros or {}), predeterminado=predeterminado,
        id_plantilla=origen.id_dashboard if origen.es_plantilla else origen.id_plantilla,
    )


async def listar(db: AsyncSession, actor: Actor) -> Dashboards:
    reporte_service.alcance(actor)
    plantillas = await _plantillas(db)
    propios: list[DashboardReporte] = []
    if actor.id_usuario is not None:
        propios = list(await db.scalars(
            select(DashboardReporte).where(DashboardReporte.id_usuario == actor.id_usuario).order_by(DashboardReporte.id_dashboard)
        ))
        if not propios:
            # Primera vez: su copia de la plantilla general, ya lista para modificar.
            copia = _copia(plantillas[0], actor.id_usuario, nombre="Mi dashboard", predeterminado=True)
            db.add(copia)
            await db.commit()
            propios = [copia]
    return Dashboards(dashboards=[_leer(d) for d in propios], plantillas=[_leer(p) for p in plantillas])


async def obtener(db: AsyncSession, actor: Actor, id_dashboard: int) -> DashboardReporte:
    reporte_service.alcance(actor)
    d = await db.get(DashboardReporte, id_dashboard)
    # Los de otra persona no existen para el actor.
    if d is None or (not d.es_plantilla and d.id_usuario != actor.id_usuario):
        raise NotFoundError(f"Dashboard con id {id_dashboard} no existe")
    return d


async def crear(db: AsyncSession, actor: Actor, data: DashboardIn) -> DashboardRead:
    reporte_service.alcance(actor)
    if data.plantilla:
        exigir(actor.alcance_total, MSG_PLANTILLA)
        dueno = None
    else:
        dueno = _propio(actor)
    d = DashboardReporte(id_usuario=dueno, nombre=data.nombre, descripcion=data.descripcion, widgets=[], filtros={})
    if data.id_origen is not None:
        origen = await obtener(db, actor, data.id_origen)
        d.descripcion = data.descripcion if data.descripcion is not None else origen.descripcion
        d.widgets, d.filtros = list(origen.widgets), dict(origen.filtros or {})
        d.id_plantilla = None if dueno is None else (origen.id_dashboard if origen.es_plantilla else origen.id_plantilla)
    if data.widgets is not None:
        d.widgets = _validar_widgets(data.widgets)
    if data.filtros is not None:
        d.filtros = data.filtros.model_dump(mode="json")
    db.add(d)
    await db.commit()
    await db.refresh(d)
    return _leer(d)


async def actualizar(db: AsyncSession, actor: Actor, id_dashboard: int, data: DashboardUpdate) -> DashboardRead:
    d = await obtener(db, actor, id_dashboard)
    if d.es_plantilla:
        exigir(actor.alcance_total, MSG_PLANTILLA)
        if data.predeterminado:
            raise BusinessRuleError("Una plantilla no puede ser tu dashboard predeterminado")
    cambios = data.model_dump(exclude_unset=True)
    if "nombre" in cambios and data.nombre:
        d.nombre = data.nombre
    if "descripcion" in cambios:
        d.descripcion = data.descripcion
    if data.widgets is not None:
        d.widgets = _validar_widgets(data.widgets)
    if data.filtros is not None:
        d.filtros = data.filtros.model_dump(mode="json")
    if data.predeterminado:
        await db.execute(
            update(DashboardReporte).where(DashboardReporte.id_usuario == d.id_usuario, DashboardReporte.id_dashboard != d.id_dashboard)
            .values(predeterminado=False)
        )
        d.predeterminado = True
    elif data.predeterminado is False:
        d.predeterminado = False
    await db.commit()
    await db.refresh(d)
    return _leer(d)


async def restablecer(db: AsyncSession, actor: Actor, id_dashboard: int) -> DashboardRead:
    """Vuelve a los widgets y filtros de su plantilla."""
    d = await obtener(db, actor, id_dashboard)
    if d.es_plantilla:
        raise BusinessRuleError("Una plantilla no se restablece; edítala directamente")
    plantilla = await db.get(DashboardReporte, d.id_plantilla) if d.id_plantilla else None
    if plantilla is None or not plantilla.es_plantilla:
        raise BusinessRuleError("Este dashboard no viene de una plantilla vigente")
    d.widgets, d.filtros = list(plantilla.widgets), dict(plantilla.filtros or {})
    await db.commit()
    await db.refresh(d)
    return _leer(d)


async def eliminar(db: AsyncSession, actor: Actor, id_dashboard: int) -> None:
    d = await obtener(db, actor, id_dashboard)
    if d.es_plantilla:
        exigir(actor.alcance_total, MSG_PLANTILLA)
        restantes = await db.scalar(
            select(DashboardReporte.id_dashboard).where(DashboardReporte.id_usuario.is_(None), DashboardReporte.id_dashboard != d.id_dashboard).limit(1)
        )
        if restantes is None:
            raise BusinessRuleError("Debe quedar al menos una plantilla")
    await db.delete(d)
    await db.commit()
