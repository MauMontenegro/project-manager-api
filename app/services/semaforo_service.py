"""Semáforos calculados del proyecto: de plazo y de costo.

Plazo (el peor de estos criterios):
- Avance esperado a hoy: cada etapa con fechas cubre su rango del avance (según su peso, ver `ponderacion`) y avanza
  por días hábiles entre su inicio y su fin. Desfase contra el avance real ≥ 15 puntos → Rojo; ≥ 5 → Amarillo.
- Fin actual (fecha proyectada por la ruta crítica, ver pronostico_service; nunca antes de hoy) contra el **plan
  inicial** (fin de la última tarea en la línea base v1, ver desfase_service; sin tareas, la fecha comprometida):
  > 10 días hábiles después → Rojo; después → Amarillo. Son los mismos días que la columna «Desfase», así que los
  atrasos aceptados con cambios aprobados también cuentan.
Un proyecto `Completado` se mide igual con su fecha real de cierre. Uno `Cancelado` conserva sus semáforos.

Costo (valor ganado, ver finanzas_service): CPI < 0.85 o costo estimado al terminar (EAC) > 110 % del presupuesto →
Rojo; CPI < 0.95 o EAC > presupuesto → Amarillo; si no, Verde. Sin costo real todavía, no se evalúa (nulo).

Como dependen de la fecha, se recalculan al guardar y, una vez al día, al consultar.
"""
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.configuracion import ConfiguracionLaboral
from app.models.enums import EstadoProyecto, Semaforo
from app.models.operacion import EtapaProyecto
from app.models.proyecto import Proyecto
from app.services import calendario, conjunto_service, configuracion_service, desfase_service, ponderacion, pronostico_service

DESFASE_AMARILLO = Decimal(5)
DESFASE_ROJO = Decimal(15)
DIAS_PROYECTADOS_ROJO = 10
CPI_AMARILLO, CPI_ROJO = Decimal("0.95"), Decimal("0.85")
EAC_ROJO = Decimal("1.10")
GRAVEDAD = {Semaforo.VERDE: 0, Semaforo.AMARILLO: 1, Semaforo.ROJO: 2}


def avance_esperado(etapas: Sequence[EtapaProyecto], hoy: date, config: ConfiguracionLaboral) -> Decimal | None:
    """Avance que debería llevar el proyecto hoy según el plan; `None` si ninguna etapa tiene fechas."""
    ordenadas = sorted(etapas, key=lambda e: e.orden_secuencia)
    pesos = ponderacion.pesos_etapas([(e.orden_secuencia, e.horas_estimadas) for e in ordenadas])
    esperado: Decimal | None = None
    piso = Decimal(0)
    for etapa in ordenadas:
        techo = piso + pesos[etapa.orden_secuencia]
        inicio, fin = etapa.fecha_inicio_est, etapa.fecha_fin_est
        if inicio is not None and fin is not None:
            if hoy < inicio:
                valor = Decimal(0)
            elif hoy >= fin:
                valor = techo
            else:
                total = calendario.dias_habiles_entre(config, inicio, fin)
                fraccion = Decimal(calendario.dias_habiles_entre(config, inicio, hoy)) / total if total > 0 else Decimal(1)
                valor = piso + (techo - piso) * fraccion
            esperado = valor if esperado is None else max(esperado, valor)
        piso = techo
    return esperado.quantize(Decimal(1), ROUND_HALF_UP) if esperado is not None else None


def _por_dias(dias: int) -> Semaforo:
    return Semaforo.ROJO if dias > DIAS_PROYECTADOS_ROJO else Semaforo.AMARILLO if dias > 0 else Semaforo.VERDE


def calcular(
    proyecto: Proyecto, etapas: Sequence[EtapaProyecto], hoy: date, config: ConfiguracionLaboral,
    referencia: date | None = None, nombre_referencia: str = "del plan inicial",
) -> tuple[Semaforo, str]:
    """`referencia`: el plan inicial (o, sin tareas, la fecha comprometida)."""
    estado = EstadoProyecto(proyecto.estado_proyecto)
    real = proyecto.porcentaje_avance.quantize(Decimal(1), ROUND_HALF_UP)

    if estado == EstadoProyecto.COMPLETADO:
        cierre = proyecto.fecha_real_cierre or hoy
        dias = calendario.dias_habiles_entre(config, referencia, cierre) if referencia else 0
        if dias > 0:
            return _por_dias(dias), f"Cerró {dias} días hábiles después {nombre_referencia}"
        return Semaforo.VERDE, "Completado a tiempo" if referencia else "Completado"

    candidatos: list[tuple[Semaforo, str]] = []
    esperado = avance_esperado(etapas, hoy, config)
    if esperado is not None:
        desfase = esperado - real
        detalle = f"Avance {real} % vs. {esperado} % esperado"
        semaforo = Semaforo.ROJO if desfase >= DESFASE_ROJO else Semaforo.AMARILLO if desfase >= DESFASE_AMARILLO else Semaforo.VERDE
        candidatos.append((semaforo, detalle))

    fin = max(proyecto.fecha_proyectada or hoy, hoy)
    if referencia:
        dias = calendario.dias_habiles_entre(config, referencia, fin)
        if dias > 0:
            cuando = "hoy" if fin == hoy else f"el {fin:%d/%m/%Y}"
            candidatos.append((_por_dias(dias), f"Terminaría {cuando}: {dias} días hábiles después {nombre_referencia}"))

    if candidatos:
        return max(candidatos, key=lambda c: GRAVEDAD[c[0]])
    if referencia:
        return Semaforo.VERDE, "En plazo (sin fechas en las etapas para medir el avance esperado)"
    return Semaforo.VERDE, "Sin fechas planificadas para evaluar"


def de_costo(cpi: Decimal | None, eac: Decimal | None, bac: Decimal, con_presupuesto: bool) -> tuple[Semaforo | None, str | None]:
    if cpi is None or eac is None or bac <= 0:
        return None, "Sin costo real registrado todavía"
    proporcion = eac / bac
    referencia = "del presupuesto" if con_presupuesto else "del costo planeado"
    detalle = f"CPI {cpi:.2f} · estimado al terminar {proporcion * 100:.0f} % {referencia}"
    if cpi < CPI_ROJO or proporcion > EAC_ROJO:
        return Semaforo.ROJO, detalle
    if cpi < CPI_AMARILLO or proporcion > 1:
        return Semaforo.AMARILLO, detalle
    return Semaforo.VERDE, detalle


async def evaluar_costo(db: AsyncSession, proyecto: Proyecto, hoy: date, config: ConfiguracionLaboral) -> None:
    from app.services import finanzas_service  # evita el ciclo finanzas → semaforo

    ind = await finanzas_service.indicadores(db, proyecto, hoy=hoy, config=config)
    semaforo, motivo = de_costo(ind.cpi, ind.eac, ind.bac, ind.con_presupuesto)
    proyecto.semaforo_costo = semaforo.value if semaforo else None
    proyecto.semaforo_costo_motivo = motivo


async def evaluar(
    db: AsyncSession, proyecto: Proyecto, etapas: Sequence[EtapaProyecto] | None = None, *,
    hoy: date | None = None, config: ConfiguracionLaboral | None = None,
) -> None:
    """Recalcula fecha proyectada y semáforos de un proyecto con etapas (no confirma). Un conjunto se consolida."""
    if proyecto.es_conjunto:
        await conjunto_service.consolidar(db, proyecto)
        return
    hoy = hoy or calendario.hoy()
    config = config or await configuracion_service.obtener(db)
    if etapas is None:
        etapas = list(await db.scalars(select(EtapaProyecto).where(EtapaProyecto.id_proyecto == proyecto.id_proyecto)))
    if proyecto.estado_proyecto != EstadoProyecto.CANCELADO.value:
        pronostico = await pronostico_service.calcular(db, proyecto, config=config, hoy=hoy)
        proyecto.fecha_proyectada = pronostico.fin_de(proyecto)
        await desfase_service.aplicar(db, [proyecto])
        referencia, nombre = proyecto.fecha_plan_inicial, "del plan inicial"
        if referencia is None:
            referencia, nombre = proyecto.fecha_comprometida, "de la fecha comprometida"
        semaforo, motivo = calcular(proyecto, etapas, hoy, config, referencia, nombre)
        proyecto.semaforo, proyecto.semaforo_motivo = semaforo.value, motivo[:200]
        await evaluar_costo(db, proyecto, hoy, config)
    proyecto.semaforo_fecha = hoy


async def recalcular(db: AsyncSession, proyecto: Proyecto) -> None:
    """Recalcula un proyecto con sus etapas tal como están en la sesión (sin confirmar), y su conjunto."""
    await db.flush()
    await evaluar(db, proyecto)
    await conjunto_service.consolidar_padre_de(db, proyecto)


async def refrescar_vencidos(db: AsyncSession) -> None:
    """Recalcula los proyectos abiertos cuyos semáforos no se han evaluado hoy."""
    hoy = calendario.hoy()
    pendientes = list(await db.scalars(
        select(Proyecto)
        .where(
            Proyecto.estado_proyecto.not_in([EstadoProyecto.COMPLETADO.value, EstadoProyecto.CANCELADO.value]),
            Proyecto.es_conjunto.is_(False),
            or_(Proyecto.semaforo_fecha.is_(None), Proyecto.semaforo_fecha < hoy),
        )
        .options(selectinload(Proyecto.etapas))
    ))
    if not pendientes:
        return
    config = await configuracion_service.obtener(db)
    padres = set()
    for proyecto in pendientes:
        await evaluar(db, proyecto, proyecto.etapas, hoy=hoy, config=config)
        if proyecto.id_proyecto_padre is not None:
            padres.add(proyecto.id_proyecto_padre)
    for id_padre in padres:
        await conjunto_service.consolidar(db, await db.get(Proyecto, id_padre))
    await db.commit()
