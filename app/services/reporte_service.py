"""Reportes gerenciales: un catálogo de métricas sobre el que cada persona arma sus dashboards.

- Fuente: de dónde salen las filas (proyectos, tareas, bloqueos o carga por persona y semana). Cada una declara sus
  dimensiones (por qué se puede agrupar y filtrar) y sus medidas (qué se cuenta, suma, promedia o divide).
- Una consulta pide medidas de una fuente, agrupadas por una dimensión y, opcionalmente, partidas en series por otra.
  Las filas se arman en Python: el volumen de la DTI es chico y así las reglas de negocio (desfase en días hábiles,
  capacidad por semana) son las mismas que en el resto de la API.
- Alcance: el Administrador y el Director (y la Dirección) ven toda la DTI y puede acotar a un departamento; un Gerente, solo su
  departamento, pida lo que pida. Las demás personas no tienen reportes.
- Los proyectos conjuntos no cuentan como proyecto: cuentan sus subproyectos, cada uno en su departamento.
"""
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, ForbiddenError
from app.core.security import Actor
from app.models.enums import (
    CausaRaiz, Departamento, DepartamentoProyecto, EstadoProyecto, EstadoTarea, ResponsableOrigen, RolSistema, Semaforo,
    TipoRecurso,
)
from app.models.equipo_trabajo import EquipoTrabajo, equipo_trabajo_miembro
from app.models.operacion import BloqueoInterrupcion, Tarea
from app.models.organizacion import Empresa, Usuario
from app.models.proyecto import Proyecto
from app.schemas.reporte import (
    AlcanceReporte, CatalogoReporte, ConsultaReporte, DimensionInfo, FilaReporte, FuenteInfo, MedidaInfo, ResultadoReporte,
)
from app.services import bloqueo_service, calendario, capacidad_service, configuracion_service

SIN_DEPARTAMENTO = "Sin departamento"
OTROS = "Otros"
CERRADOS = {EstadoProyecto.FINALIZADO.value, EstadoProyecto.CANCELADO.value}
# Carga por defecto (sin periodo): esta semana y las siguientes. Con periodo, como mucho este número de semanas.
SEMANAS_CARGA = 8
MAX_SEMANAS_CARGA = 26


# ---------- Catálogo ----------
@dataclass(frozen=True)
class Dimension:
    id: str
    etiqueta: str
    # Valores posibles en su orden natural (enums); `None` si salen de los datos (personas, proyectos).
    valores: tuple[str, ...] | None = None
    # Mes o semana: se ordena por tiempo y se rellenan los huecos.
    temporal: str | None = None

    @property
    def admite_serie(self) -> bool:
        """Solo dimensiones con pocos valores fijos: cada serie lleva su color y su lugar en la leyenda."""
        return self.valores is not None and len(self.valores) <= 8


@dataclass(frozen=True)
class Medida:
    id: str
    etiqueta: str
    # n: conteo · h: horas · %: porcentaje · d: días hábiles
    unidad: str
    # conteo | suma | promedio | razon (100 × Σcampo / Σbase) | distintos (valores distintos de `campo`)
    agregacion: str
    campo: str | None = None
    base: str | None = None
    # Solo cuentan las filas en que este campo es verdadero.
    condicion: str | None = None
    descripcion: str = ""

    @property
    def aditiva(self) -> bool:
        """Se puede apilar o repartir en una dona: el total es la suma de las partes."""
        return self.agregacion in ("conteo", "suma")

    def info(self) -> MedidaInfo:
        return MedidaInfo(id=self.id, etiqueta=self.etiqueta, unidad=self.unidad, descripcion=self.descripcion, aditiva=self.aditiva)


@dataclass(frozen=True)
class Fuente:
    id: str
    etiqueta: str
    descripcion: str
    periodo: str
    dimensiones: tuple[Dimension, ...]
    medidas: tuple[Medida, ...]
    cargar: Callable[[AsyncSession, "Contexto"], Awaitable[list[dict[str, Any]]]]

    def dimension(self, id_: str) -> Dimension:
        for d in self.dimensiones:
            if d.id == id_:
                return d
        raise BusinessRuleError(f"La fuente «{self.etiqueta}» no tiene la dimensión «{id_}»")

    def medida(self, id_: str) -> Medida:
        for m in self.medidas:
            if m.id == id_:
                return m
        raise BusinessRuleError(f"La fuente «{self.etiqueta}» no tiene la medida «{id_}»")


@dataclass
class Contexto:
    """Alcance y filtros globales ya resueltos para una consulta."""

    departamento: str | None
    id_equipo_trabajo: int | None
    desde: date | None
    hasta: date | None
    hoy: date = field(default_factory=calendario.hoy)


def _valores(enum) -> tuple[str, ...]:
    return tuple(e.value for e in enum)


DEPARTAMENTOS = _valores(DepartamentoProyecto) + (SIN_DEPARTAMENTO,)
DEPARTAMENTOS_PERSONA = _valores(Departamento) + (SIN_DEPARTAMENTO,)


def _mes(d: date | None) -> str | None:
    return d.strftime("%Y-%m") if d else None


def _semana(d: date | None) -> str | None:
    return capacidad_service.lunes_de(d).isoformat() if d else None


async def _miembros(db: AsyncSession, id_equipo_trabajo: int) -> set[int]:
    return set(await db.scalars(
        select(equipo_trabajo_miembro.c.id_usuario).where(equipo_trabajo_miembro.c.id_equipo_trabajo == id_equipo_trabajo)
    ))


# ----- Proyectos -----
async def _proyectos(db: AsyncSession, ctx: Contexto) -> list[dict[str, Any]]:
    horas = {
        i: (asignadas or Decimal(0), reales or Decimal(0))
        for i, asignadas, reales in await db.execute(
            select(Tarea.id_proyecto, func.sum(Tarea.horas_asignadas), func.sum(Tarea.horas_reales))
            .where(Tarea.id_proyecto.is_not(None)).group_by(Tarea.id_proyecto)
        )
    }
    bloqueos = dict((await db.execute(
        select(BloqueoInterrupcion.id_proyecto, func.count())
        .where(BloqueoInterrupcion.fecha_fin_bloqueo.is_(None)).group_by(BloqueoInterrupcion.id_proyecto)
    )).all())
    fin = func.coalesce(Proyecto.fecha_comprometida, Proyecto.fecha_tentativa)
    stmt = (
        select(Proyecto, Usuario.nombre, EquipoTrabajo.nombre)
        .join(Usuario, Usuario.id_usuario == Proyecto.lider_id)
        .outerjoin(EquipoTrabajo, EquipoTrabajo.id_equipo_trabajo == Proyecto.id_equipo_trabajo)
        .where(not_(Proyecto.es_conjunto))
    )
    if ctx.departamento:
        stmt = stmt.where(Proyecto.departamento == ctx.departamento)
    if ctx.id_equipo_trabajo:
        stmt = stmt.where(Proyecto.id_equipo_trabajo == ctx.id_equipo_trabajo)
    # Periodo: los proyectos cuyo plan se cruza con el rango.
    if ctx.desde:
        stmt = stmt.where(or_(fin.is_(None), fin >= ctx.desde))
    if ctx.hasta:
        stmt = stmt.where(or_(Proyecto.fecha_inicio.is_(None), Proyecto.fecha_inicio <= ctx.hasta))

    filas = []
    for p, lider, equipo in await db.execute(stmt):
        abierto = p.estado_proyecto not in CERRADOS
        asignadas, reales = horas.get(p.id_proyecto, (Decimal(0), Decimal(0)))
        presupuesto = p.horas_presupuestadas
        filas.append({
            "departamento": p.departamento or SIN_DEPARTAMENTO, "estado": p.estado_proyecto, "semaforo": p.semaforo,
            "semaforo_costo": p.semaforo_costo or "Sin medir",
            "situacion": "Abierto" if abierto else "Cerrado", "etapa": p.etapa_actual or "Sin etapa", "lider": lider,
            "equipo_trabajo": equipo or "Sin equipo de trabajo", "proyecto": p.nombre_proyecto, "mes_fin": _mes(p.fecha_fin),
            "abierto": abierto, "en_riesgo": abierto and p.semaforo != Semaforo.VERDE.value,
            "atrasado": abierto and p.fecha_fin is not None and p.fecha_fin < ctx.hoy,
            "costo_en_riesgo": abierto and p.semaforo_costo in (Semaforo.AMARILLO.value, Semaforo.ROJO.value),
            "fin_proyectado_tarde": abierto and p.fecha_proyectada is not None and p.fecha_fin is not None and p.fecha_proyectada > p.fecha_fin,
            "avance": float(p.porcentaje_avance), "horas_presupuestadas": float(presupuesto or 0),
            "horas_planeadas": float(asignadas), "horas_reales": float(reales),
            # Consumo del presupuesto: solo entre los proyectos que tienen uno.
            "reales_con_presupuesto": float(reales) if presupuesto else 0.0, "presupuesto": float(presupuesto or 0),
            "bloqueos_abiertos": bloqueos.get(p.id_proyecto, 0),
        })
    return filas


# ----- Tareas -----
async def _tareas(db: AsyncSession, ctx: Contexto) -> list[dict[str, Any]]:
    config = await configuracion_service.obtener(db)
    stmt = (
        select(
            Tarea, Proyecto.departamento, Proyecto.nombre_proyecto, Proyecto.id_equipo_trabajo, Usuario.nombre, Usuario.departamento,
            Empresa.nombre_empresa,
        )
        .outerjoin(Proyecto, Proyecto.id_proyecto == Tarea.id_proyecto)
        .outerjoin(Empresa, Empresa.id_empresa == Tarea.id_empresa)
        .join(Usuario, Usuario.id_usuario == Tarea.id_usuario)
    )
    # Las de proyecto, por el departamento del proyecto; las de operación (recurrentes y soportes), por el de la persona.
    if ctx.departamento:
        stmt = stmt.where(or_(
            Proyecto.departamento == ctx.departamento,
            and_(Tarea.id_proyecto.is_(None), Usuario.departamento == ctx.departamento),
        ))
    if ctx.id_equipo_trabajo:
        miembros = await _miembros(db, ctx.id_equipo_trabajo)
        stmt = stmt.where(or_(
            Proyecto.id_equipo_trabajo == ctx.id_equipo_trabajo,
            and_(Tarea.id_proyecto.is_(None), Tarea.id_usuario.in_(miembros)),
        ))
    if ctx.desde:
        stmt = stmt.where(Tarea.fecha_fin >= ctx.desde)
    if ctx.hasta:
        stmt = stmt.where(Tarea.fecha_inicio <= ctx.hasta)

    filas = []
    for t, depto_proyecto, proyecto, _, persona, depto_persona, empresa in await db.execute(stmt):
        operacion = t.id_proyecto is None
        finalizada = t.estado == EstadoTarea.FINALIZADO.value
        vencida = not finalizada and t.fecha_fin < ctx.hoy
        atraso = 0 if operacion else max(0, bloqueo_service.desfase(config, t, ctx.hoy))
        limite = t.fecha_fin_base or t.fecha_fin
        a_tiempo = finalizada and t.fecha_finalizacion is not None and calendario.fecha_local(t.fecha_finalizacion) <= limite
        con_reales = finalizada and t.horas_reales is not None
        filas.append({
            "departamento": (depto_persona if operacion else depto_proyecto) or SIN_DEPARTAMENTO,
            "tipo": "Soporte" if t.soporte else "Operación" if operacion else "Proyecto", "estado": t.estado, "persona": persona,
            "empresa": empresa or "Sin empresa",
            "proyecto": "Soporte" if t.soporte else "Operación" if operacion else proyecto,
            "situacion": "Finalizada" if finalizada else "Vencida" if vencida else "En plazo",
            "mes_fin": _mes(t.fecha_fin), "semana_fin": _semana(t.fecha_fin),
            "abierta": not finalizada, "finalizada": finalizada, "vencida": vencida, "a_tiempo": a_tiempo,
            "con_desfase": atraso > 0, "desfase": atraso,
            "horas_asignadas": float(t.horas_asignadas), "horas_reales": float(t.horas_reales or 0),
            "reales_fin": float(t.horas_reales or 0) if con_reales else 0.0,
            "asignadas_fin": float(t.horas_asignadas) if con_reales else 0.0,
        })
    return filas


# ----- Bloqueos -----
async def _bloqueos(db: AsyncSession, ctx: Contexto) -> list[dict[str, Any]]:
    if await bloqueo_service.sincronizar_dependencias(db):
        await db.commit()
    config, ahora, tz = await configuracion_service.obtener(db), calendario.ahora(), calendario.zona()
    stmt = (
        select(BloqueoInterrupcion, Proyecto.departamento, Proyecto.nombre_proyecto, Usuario.nombre)
        .join(Proyecto, Proyecto.id_proyecto == BloqueoInterrupcion.id_proyecto)
        .outerjoin(Tarea, Tarea.id_tarea == BloqueoInterrupcion.id_tarea)
        .outerjoin(Usuario, Usuario.id_usuario == Tarea.id_usuario)
    )
    if ctx.departamento:
        stmt = stmt.where(Proyecto.departamento == ctx.departamento)
    if ctx.id_equipo_trabajo:
        stmt = stmt.where(Proyecto.id_equipo_trabajo == ctx.id_equipo_trabajo)
    # Periodo: los bloqueos vigentes en algún momento del rango.
    if ctx.desde:
        inicio = datetime.combine(ctx.desde, time.min, tz)
        stmt = stmt.where(or_(BloqueoInterrupcion.fecha_fin_bloqueo.is_(None), BloqueoInterrupcion.fecha_fin_bloqueo >= inicio))
    if ctx.hasta:
        stmt = stmt.where(BloqueoInterrupcion.fecha_inicio_bloqueo < datetime.combine(ctx.hasta + timedelta(days=1), time.min, tz))

    filas = []
    for b, departamento, proyecto, persona in await db.execute(stmt):
        abierto = b.fecha_fin_bloqueo is None
        if not abierto and b.dias_impacto is not None:
            dias, horas = b.dias_impacto, b.horas_impacto or Decimal(0)
        else:
            dias, horas = calendario.duracion_habil(config, [bloqueo_service.periodo(b, ahora)])
        filas.append({
            "departamento": departamento or SIN_DEPARTAMENTO, "causa": b.causa_raiz, "origen": b.responsable_origen,
            "estado": "Abierto" if abierto else "Cerrado", "tipo": "Automático" if b.automatico else "Manual",
            "proyecto": proyecto, "persona": persona or "Sin tarea", "mes_inicio": _mes(calendario.fecha_local(b.fecha_inicio_bloqueo)),
            "abierto": abierto, "dias": float(dias), "horas": float(horas),
            "compromiso_vencido": abierto and b.fecha_compromiso is not None and b.fecha_compromiso < ctx.hoy,
        })
    return filas


# ----- Carga -----
def _nivel(utilizacion: Decimal | None) -> str:
    if utilizacion is None:
        return "Sin capacidad"
    if utilizacion > 100:
        return "Sobrecarga (>100%)"
    if utilizacion >= 85:
        return "Alta (85–100%)"
    if utilizacion >= 50:
        return "Normal (50–85%)"
    return "Baja (<50%)"


NIVELES_CARGA = ("Sobrecarga (>100%)", "Alta (85–100%)", "Normal (50–85%)", "Baja (<50%)", "Sin capacidad")


async def _carga(db: AsyncSession, ctx: Contexto) -> list[dict[str, Any]]:
    stmt = select(Usuario).where(Usuario.activo.is_(True), Usuario.tipo_recurso != TipoRecurso.ACTIVO.value).order_by(Usuario.nombre)
    if ctx.departamento:
        stmt = stmt.where(Usuario.departamento == ctx.departamento)
    if ctx.id_equipo_trabajo:
        stmt = stmt.where(Usuario.id_usuario.in_(await _miembros(db, ctx.id_equipo_trabajo)))
    usuarios = list(await db.scalars(stmt))
    desde = ctx.desde or ctx.hoy
    semanas = SEMANAS_CARGA
    if ctx.hasta:
        semanas = max(1, min(MAX_SEMANAS_CARGA, (capacidad_service.lunes_de(ctx.hasta) - capacidad_service.lunes_de(desde)).days // 7 + 1))
    capacidad = await capacidad_service.calcular(db, usuarios, desde, semanas)
    por_id = {u.id_usuario: u for u in usuarios}

    filas = []
    for c in capacidad:
        u = por_id[c.id_usuario]
        for s in c.semanas:
            filas.append({
                "persona": u.nombre, "id_persona": u.id_usuario, "departamento": u.departamento or SIN_DEPARTAMENTO,
                "tipo_recurso": u.tipo_recurso, "semana": s.inicio.isoformat(), "nivel": _nivel(s.utilizacion),
                "disponibles": float(s.horas_disponibles), "asignadas": float(s.horas_asignadas),
                "libres": float(max(Decimal(0), s.horas_disponibles - s.horas_asignadas)),
                "op_disponibles": float(s.horas_operacion_disponibles), "op_asignadas": float(s.horas_operacion_asignadas),
                "sobrecarga": s.utilizacion is not None and s.utilizacion > 100,
                "dias_ausencia": s.dias_ausencia,
            })
    return filas


FUENTES: dict[str, Fuente] = {f.id: f for f in (
    Fuente(
        id="proyectos", etiqueta="Proyectos", cargar=_proyectos,
        descripcion="Proyectos y subproyectos (un conjunto cuenta por cada subproyecto, en su departamento).",
        periodo="Proyectos cuyo plan (inicio a fecha comprometida) se cruza con el periodo",
        dimensiones=(
            Dimension("departamento", "Departamento", DEPARTAMENTOS),
            Dimension("semaforo", "Semáforo de plazo", _valores(Semaforo)),
            Dimension("semaforo_costo", "Semáforo de costo", (*_valores(Semaforo), "Sin medir")),
            Dimension("estado", "Estatus", _valores(EstadoProyecto)),
            Dimension("situacion", "Abierto / cerrado", ("Abierto", "Cerrado")),
            Dimension("etapa", "Etapa actual"),
            Dimension("lider", "Líder"),
            Dimension("equipo_trabajo", "Equipo de trabajo"),
            Dimension("proyecto", "Proyecto"),
            Dimension("mes_fin", "Mes de compromiso", temporal="mes"),
        ),
        medidas=(
            Medida("proyectos", "Proyectos", "n", "conteo"),
            Medida("abiertos", "Proyectos abiertos", "n", "conteo", condicion="abierto", descripcion="Ni completados ni cancelados"),
            Medida("en_riesgo", "En riesgo", "n", "conteo", condicion="en_riesgo", descripcion="Abiertos en amarillo o rojo"),
            Medida("atrasados", "Atrasados", "n", "conteo", condicion="atrasado", descripcion="Abiertos con la fecha comprometida vencida"),
            Medida("costo_en_riesgo", "Costo en riesgo", "n", "conteo", condicion="costo_en_riesgo", descripcion="Abiertos con semáforo de costo amarillo o rojo"),
            Medida("fin_proyectado_tarde", "Fin proyectado tarde", "n", "conteo", condicion="fin_proyectado_tarde",
                   descripcion="Abiertos cuya ruta crítica termina después de la fecha comprometida"),
            Medida("pct_en_riesgo", "% en riesgo", "%", "razon", campo="en_riesgo", base="abierto"),
            Medida("avance_promedio", "Avance promedio", "%", "promedio", campo="avance"),
            Medida("horas_presupuestadas", "Horas presupuestadas", "h", "suma", campo="horas_presupuestadas"),
            Medida("horas_planeadas", "Horas en tareas", "h", "suma", campo="horas_planeadas"),
            Medida("horas_reales", "Horas reales", "h", "suma", campo="horas_reales"),
            Medida("consumo_presupuesto", "Consumo del presupuesto", "%", "razon", campo="reales_con_presupuesto", base="presupuesto",
                   descripcion="Horas reales / presupuestadas, entre los proyectos con presupuesto"),
            Medida("bloqueos_abiertos", "Pausas abiertas", "n", "suma", campo="bloqueos_abiertos"),
        ),
    ),
    Fuente(
        id="tareas", etiqueta="Tareas", cargar=_tareas,
        descripcion="Tareas de proyecto, de operación (recurrentes) y soportes. Las de operación y los soportes cuentan en el departamento de la persona.",
        periodo="Tareas cuyo rango de fechas se cruza con el periodo",
        dimensiones=(
            Dimension("departamento", "Departamento", DEPARTAMENTOS_PERSONA),
            Dimension("tipo", "Tipo de trabajo", ("Proyecto", "Operación", "Soporte")),
            Dimension("estado", "Estado", _valores(EstadoTarea)),
            Dimension("situacion", "Situación", ("En plazo", "Vencida", "Finalizada")),
            Dimension("persona", "Persona"),
            Dimension("proyecto", "Proyecto"),
            Dimension("empresa", "Empresa atendida (soportes)"),
            Dimension("mes_fin", "Mes de fecha límite", temporal="mes"),
            Dimension("semana_fin", "Semana de fecha límite", temporal="semana"),
        ),
        medidas=(
            Medida("tareas", "Tareas", "n", "conteo"),
            Medida("abiertas", "Abiertas", "n", "conteo", condicion="abierta"),
            Medida("finalizadas", "Finalizadas", "n", "conteo", condicion="finalizada"),
            Medida("vencidas", "Vencidas", "n", "conteo", condicion="vencida", descripcion="Abiertas con la fecha límite pasada"),
            Medida("pct_vencidas", "% vencidas", "%", "razon", campo="vencida", base="abierta", descripcion="Vencidas / abiertas"),
            Medida("cumplimiento", "Entregadas a tiempo", "%", "razon", campo="a_tiempo", base="finalizada",
                   descripcion="Finalizadas a más tardar en su fecha límite original"),
            Medida("con_desfase", "Con desfase", "n", "conteo", condicion="con_desfase"),
            Medida("desfase_total", "Días de desfase", "d", "suma", campo="desfase",
                   descripcion="Días hábiles de atraso contra la línea base (tareas de proyecto)"),
            Medida("desfase_promedio", "Desfase promedio", "d", "promedio", campo="desfase", condicion="con_desfase",
                   descripcion="Entre las tareas con atraso"),
            Medida("horas_asignadas", "Horas asignadas", "h", "suma", campo="horas_asignadas"),
            Medida("horas_reales", "Horas reales", "h", "suma", campo="horas_reales"),
            Medida("desviacion_horas", "Horas reales vs. estimadas", "%", "razon", campo="reales_fin", base="asignadas_fin",
                   descripcion="Entre las finalizadas con horas reales: 100% = justo lo estimado"),
            Medida("personas", "Personas", "n", "distintos", campo="persona"),
        ),
    ),
    Fuente(
        id="bloqueos", etiqueta="Pausas", cargar=_bloqueos,
        descripcion="Pausas de tareas y etapas, con su tiempo en días hábiles.",
        periodo="Pausas vigentes en algún momento del periodo",
        dimensiones=(
            Dimension("departamento", "Departamento", DEPARTAMENTOS),
            Dimension("causa", "Causa raíz", _valores(CausaRaiz)),
            Dimension("origen", "Responsable de origen", _valores(ResponsableOrigen)),
            Dimension("estado", "Abierta / cerrada", ("Abierto", "Cerrado")),
            Dimension("tipo", "Manual / automático", ("Manual", "Automático")),
            Dimension("proyecto", "Proyecto"),
            Dimension("persona", "Persona"),
            Dimension("mes_inicio", "Mes de inicio", temporal="mes"),
        ),
        medidas=(
            Medida("bloqueos", "Pausas", "n", "conteo"),
            Medida("abiertos", "Abiertas", "n", "conteo", condicion="abierto"),
            Medida("compromisos_vencidos", "Compromisos vencidos", "n", "conteo", condicion="compromiso_vencido",
                   descripcion="Abiertas con la fecha de compromiso pasada"),
            Medida("dias", "Días en pausa", "d", "suma", campo="dias", descripcion="Suma por pausa; las abiertas, hasta hoy"),
            Medida("dias_promedio", "Días promedio por pausa", "d", "promedio", campo="dias"),
            Medida("horas", "Horas en pausa", "h", "suma", campo="horas"),
        ),
    ),
    Fuente(
        id="carga", etiqueta="Carga del equipo", cargar=_carga,
        descripcion="Capacidad vs. horas asignadas por persona y semana (proyectos y operación por separado).",
        periodo=f"Semanas del periodo (máx. {MAX_SEMANAS_CARGA}); sin periodo, esta semana y las {SEMANAS_CARGA - 1} siguientes",
        dimensiones=(
            Dimension("departamento", "Departamento", DEPARTAMENTOS_PERSONA),
            Dimension("persona", "Persona"),
            Dimension("tipo_recurso", "Tipo de recurso", (TipoRecurso.INTERNO.value, TipoRecurso.EXTERNO.value)),
            Dimension("nivel", "Nivel de carga", NIVELES_CARGA),
            Dimension("semana", "Semana", temporal="semana"),
        ),
        medidas=(
            Medida("utilizacion", "Utilización (proyectos)", "%", "razon", campo="asignadas", base="disponibles",
                   descripcion="Horas asignadas / disponibles para proyectos"),
            Medida("horas_disponibles", "Horas disponibles", "h", "suma", campo="disponibles"),
            Medida("horas_asignadas", "Horas asignadas", "h", "suma", campo="asignadas"),
            Medida("horas_libres", "Horas libres", "h", "suma", campo="libres"),
            Medida("utilizacion_operacion", "Utilización (operación)", "%", "razon", campo="op_asignadas", base="op_disponibles"),
            Medida("horas_operacion", "Horas de operación asignadas", "h", "suma", campo="op_asignadas"),
            Medida("personas", "Personas", "n", "distintos", campo="id_persona"),
            Medida("personas_sobrecargadas", "Personas sobrecargadas", "n", "distintos", campo="id_persona", condicion="sobrecarga",
                   descripcion="Con más del 100% en al menos una semana"),
            Medida("dias_ausencia", "Días de ausencia", "d", "suma", campo="dias_ausencia"),
        ),
    ),
)}


# ---------- Alcance ----------
def alcance(actor: Actor) -> AlcanceReporte:
    """Toda la DTI: Administrador, Director y Gerente de Dirección. Un Gerente: su departamento. Los demás no tienen reportes."""
    if actor.alcance_total or (actor.rol == RolSistema.GERENTE and actor.departamento == Departamento.DIRECCION):
        return AlcanceReporte(global_=True, departamento=None, departamentos=list(_valores(DepartamentoProyecto)))
    if actor.rol == RolSistema.GERENTE and actor.departamento is not None:
        return AlcanceReporte(global_=False, departamento=actor.departamento.value, departamentos=[actor.departamento.value])
    raise ForbiddenError("Los reportes son para los Gerentes, el Director y el Administrador")


def catalogo(actor: Actor) -> CatalogoReporte:
    return CatalogoReporte(
        alcance=alcance(actor),
        fuentes=[
            FuenteInfo(
                id=f.id, etiqueta=f.etiqueta, descripcion=f.descripcion, periodo=f.periodo,
                dimensiones=[
                    DimensionInfo(id=d.id, etiqueta=d.etiqueta, valores=list(d.valores) if d.valores else None,
                                  temporal=d.temporal, admite_serie=d.admite_serie)
                    for d in f.dimensiones
                ],
                medidas=[m.info() for m in f.medidas],
            )
            for f in FUENTES.values()
        ],
    )


def validar(fuente_id: str, medidas: list[str], agrupar_por: str | None, serie: str | None, filtros: dict[str, list[str]]) -> Fuente:
    """Comprueba que la consulta use solo lo que la fuente declara."""
    fuente = FUENTES.get(fuente_id)
    if fuente is None:
        raise BusinessRuleError(f"No existe la fuente «{fuente_id}»")
    for m in medidas:
        fuente.medida(m)
    if agrupar_por:
        fuente.dimension(agrupar_por)
    if serie:
        if not agrupar_por:
            raise BusinessRuleError("Para partir en series hay que agrupar primero")
        if serie == agrupar_por:
            raise BusinessRuleError("La serie debe ser una dimensión distinta de la agrupación")
        if not fuente.dimension(serie).admite_serie:
            raise BusinessRuleError(f"«{fuente.dimension(serie).etiqueta}» tiene demasiados valores para usarse como serie")
    for d in filtros:
        fuente.dimension(d)
    return fuente


# ---------- Consulta ----------
def _agregar(medida: Medida, filas: list[dict[str, Any]]) -> float | None:
    if medida.condicion:
        filas = [f for f in filas if f[medida.condicion]]
    if medida.agregacion == "conteo":
        return float(len(filas))
    if medida.agregacion == "distintos":
        return float(len({f[medida.campo] for f in filas}))
    if medida.agregacion == "suma":
        return round(sum(float(f[medida.campo]) for f in filas), 1)
    if medida.agregacion == "promedio":
        return round(sum(float(f[medida.campo]) for f in filas) / len(filas), 1) if filas else None
    base = sum(float(f[medida.base]) for f in filas)
    return round(100 * sum(float(f[medida.campo]) for f in filas) / base, 1) if base else None


def _rango_temporal(tipo: str, valores: set[str]) -> list[str]:
    """Todos los meses o semanas entre el primero y el último, para que una línea no salte huecos."""
    if not valores:
        return []
    if tipo == "mes":
        primero, ultimo = min(valores), max(valores)
        a, m = int(primero[:4]), int(primero[5:7])
        resultado = []
        while f"{a:04d}-{m:02d}" <= ultimo:
            resultado.append(f"{a:04d}-{m:02d}")
            a, m = (a + 1, 1) if m == 12 else (a, m + 1)
        return resultado
    actual, ultimo = date.fromisoformat(min(valores)), date.fromisoformat(max(valores))
    resultado = []
    while actual <= ultimo:
        resultado.append(actual.isoformat())
        actual += timedelta(weeks=1)
    return resultado


def _orden(dim: Dimension, presentes: set[str], filas: list[dict[str, Any]], medida: Medida) -> list[str]:
    if dim.temporal:
        return _rango_temporal(dim.temporal, presentes)
    if dim.valores:
        return [v for v in dim.valores if v in presentes]
    # Sin orden natural: de mayor a menor por la primera medida.
    por_grupo: dict[str, list] = defaultdict(list)
    for f in filas:
        por_grupo[f[dim.id]].append(f)
    return sorted(presentes, key=lambda g: (-(_agregar(medida, por_grupo[g]) or 0), g))


async def consultar(db: AsyncSession, actor: Actor, q: ConsultaReporte) -> ResultadoReporte:
    acceso = alcance(actor)
    fuente = validar(q.fuente, q.medidas, q.agrupar_por, q.serie, q.filtros)
    departamento = q.departamento if acceso.global_ else acceso.departamento
    if departamento and departamento not in _valores(Departamento):
        raise BusinessRuleError(f"Departamento no válido: {departamento}")
    if q.desde and q.hasta and q.hasta < q.desde:
        raise BusinessRuleError("El periodo termina antes de empezar")
    ctx = Contexto(departamento=departamento, id_equipo_trabajo=q.id_equipo_trabajo, desde=q.desde, hasta=q.hasta)

    filas = await fuente.cargar(db, ctx)
    for dim_id, valores in q.filtros.items():
        if valores:
            permitidos = set(valores)
            filas = [f for f in filas if f[dim_id] in permitidos]
    medidas = [fuente.medida(m) for m in q.medidas]
    info = [m.info() for m in medidas]
    totales = [_agregar(m, filas) for m in medidas]

    if not q.agrupar_por:
        return ResultadoReporte(medidas=info, totales=totales, grupos=[], series=[], filas=[], filas_origen=len(filas))

    dim = fuente.dimension(q.agrupar_por)
    filas = [f for f in filas if f[dim.id] is not None]
    grupos = _orden(dim, {f[dim.id] for f in filas}, filas, medidas[0])
    recortado = False
    # Demasiados grupos sin orden natural: los primeros y el resto en «Otros» (recalculado, no sumado).
    if not dim.valores and not dim.temporal and len(grupos) > q.limite:
        conservar = set(grupos[: q.limite - 1])
        filas = [f if f[dim.id] in conservar else {**f, dim.id: OTROS} for f in filas]
        grupos = grupos[: q.limite - 1] + [OTROS]
        recortado = True

    series: list[str] = []
    if q.serie:
        sdim = fuente.dimension(q.serie)
        series = [v for v in sdim.valores if any(f[sdim.id] == v for f in filas)]

    por_celda: dict[tuple[str, str | None], list[dict[str, Any]]] = defaultdict(list)
    for f in filas:
        por_celda[(f[dim.id], f[q.serie] if q.serie else None)].append(f)
    resultado = [
        FilaReporte(grupo=g, serie=s, valores=[_agregar(m, por_celda.get((g, s), [])) for m in medidas])
        for g in grupos for s in (series or [None])
    ]
    return ResultadoReporte(
        medidas=info, totales=totales, grupos=grupos, series=series, filas=resultado, recortado=recortado, filas_origen=len(filas),
    )
