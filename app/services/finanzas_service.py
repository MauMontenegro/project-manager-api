"""Finanzas del proyecto: presupuesto en dinero, gastos, valor ganado (EVM) y flujo de caja. Todo se calcula al momento.

Costos (alcance: el proyecto y, si es conjunto, sus subproyectos):
- Mano de obra: planeado = horas asignadas × costo por hora; real = horas registradas (registro_horas) × costo por hora.
- Proveedores (contratos del proyecto de primer nivel): planeado = monto del contrato; real (devengado) = pagos cuyo
  entregable se aprobó, los ya pagados y los liberados sin entregable cuya fecha programada ya pasó.
- Otros (gastos): planeado = todos; real = los de fecha a hoy (el flujo de caja usa solo los pagados).

Valor ganado:
- BAC: presupuesto aprobado (proyecto de primer nivel) o, si no hay, el costo planeado.
- PV = BAC × avance esperado; EV = BAC × avance real (ver ponderacion); AC = costo real.
- CPI = EV / AC; SPI = EV / PV; EAC = BAC / CPI; ETC = EAC − AC; VAC = BAC − EAC; TCPI = (BAC − EV) / (BAC − AC).
- Curva S semanal: PV con el plan de etapas; EV reconstruido con las fechas en que se iniciaron (primer registro de
  horas o inicio planeado) y finalizaron las tareas; AC con las fechas de registros, entregables, pagos y gastos.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.configuracion import ConfiguracionLaboral
from app.models.control import GastoProyecto, RegistroHoras
from app.models.enums import EstadoHito, EstadoProyecto, EstadoTarea, PartidaPresupuesto, Semaforo
from app.models.operacion import EtapaProyecto, Tarea
from app.models.organizacion import Usuario
from app.models.proveedor import ContratoProveedor, PagoProveedor
from app.models.proyecto import Proyecto
from app.schemas.control import (
    FlujoCaja, GastoIn, GastoRead, GastoUpdate, MesFlujo, PartidaRead, PresupuestoIn, PresupuestoRead, PuntoCurva, ValorGanado,
)
from app.services import auditoria_service, calendario, configuracion_service, ponderacion, semaforo_service, visibilidad

CERO = Decimal("0.00")
CENT = Decimal("0.01")
MSG_COSTOS = "Solo el Gerente o el Administrador ven los montos del proyecto"
MSG_GESTION = "Solo quien gestiona el proyecto (Gerente de su departamento o Administrador) administra su presupuesto y gastos"


def _r(v: Decimal) -> Decimal:
    return Decimal(v).quantize(CENT)


# ---------- Datos de costo ----------
@dataclass
class _TareaCosto:
    id_tarea: int
    id_proyecto: int
    id_usuario: int
    horas: Decimal
    inicio: date
    fin: date


@dataclass
class _Pago:
    monto: Decimal
    devengo: date | None
    programada: date | None
    pagado: date | None


@dataclass
class Costos:
    ids: list[int]
    tarifa: dict[int, Decimal | None]
    tareas: list[_TareaCosto]
    registros: list[tuple[int, int, date, Decimal]]  # id_tarea, id_usuario, fecha, horas
    gastos: list[GastoProyecto]
    contratos_total: Decimal
    pagos: list[_Pago]

    def costo_hora(self, id_usuario: int) -> Decimal:
        return self.tarifa.get(id_usuario) or CERO

    @property
    def plan_mano_obra(self) -> Decimal:
        return sum((t.horas * self.costo_hora(t.id_usuario) for t in self.tareas), CERO)

    def real_mano_obra(self, hasta: date) -> Decimal:
        return sum((h * self.costo_hora(u) for _, u, f, h in self.registros if f <= hasta), CERO)

    def real_proveedores(self, hasta: date) -> Decimal:
        return sum((p.monto for p in self.pagos if p.devengo is not None and p.devengo <= hasta), CERO)

    @property
    def plan_gastos(self) -> Decimal:
        return sum((g.monto for g in self.gastos), CERO)

    def real_gastos(self, hasta: date) -> Decimal:
        return sum((g.monto for g in self.gastos if g.fecha <= hasta), CERO)

    @property
    def plan_total(self) -> Decimal:
        return self.plan_mano_obra + self.contratos_total + self.plan_gastos

    def real_total(self, hasta: date) -> Decimal:
        return self.real_mano_obra(hasta) + self.real_proveedores(hasta) + self.real_gastos(hasta)


async def alcance(db: AsyncSession, proyecto: Proyecto) -> list[int]:
    if not proyecto.es_conjunto:
        return [proyecto.id_proyecto]
    hijos = await db.scalars(select(Proyecto.id_proyecto).where(Proyecto.id_proyecto_padre == proyecto.id_proyecto))
    return [proyecto.id_proyecto, *hijos]


async def costos(db: AsyncSession, proyecto: Proyecto) -> Costos:
    ids = await alcance(db, proyecto)
    tareas = [
        _TareaCosto(*fila) for fila in await db.execute(
            select(Tarea.id_tarea, Tarea.id_proyecto, Tarea.id_usuario, Tarea.horas_asignadas, Tarea.fecha_inicio, Tarea.fecha_fin)
            .where(Tarea.id_proyecto.in_(ids), Tarea.id_proveedor.is_(None))
        )
    ]
    registros = [
        tuple(f) for f in await db.execute(
            select(RegistroHoras.id_tarea, RegistroHoras.id_usuario, RegistroHoras.fecha, RegistroHoras.horas)
            .join(Tarea, Tarea.id_tarea == RegistroHoras.id_tarea).where(Tarea.id_proyecto.in_(ids))
        )
    ]
    personas = {t.id_usuario for t in tareas} | {r[1] for r in registros}
    tarifa = dict((await db.execute(select(Usuario.id_usuario, Usuario.costo_hora).where(Usuario.id_usuario.in_(personas)))).all()) if personas else {}
    gastos = list(await db.scalars(select(GastoProyecto).where(GastoProyecto.id_proyecto.in_(ids))))
    contratos = list(await db.scalars(
        select(ContratoProveedor).where(ContratoProveedor.id_proyecto.in_(ids))
        .options(selectinload(ContratoProveedor.pagos).selectinload(PagoProveedor.hito))
    ))
    pagos = []
    for c in contratos:
        for p in c.pagos:
            fechas = []
            if p.fecha_pago:
                fechas.append(p.fecha_pago)
            if p.hito is not None and p.hito.estado_hito == EstadoHito.APROBADO.value:
                fechas.append(calendario.fecha_local(p.hito.fecha_revision) if p.hito.fecha_revision else (p.hito.fecha_entrega_real or p.fecha_programada or calendario.hoy()))
            if p.hito is None and p.fecha_programada:
                fechas.append(p.fecha_programada)
            pagos.append(_Pago(p.monto, min(fechas) if fechas else None, p.fecha_programada, p.fecha_pago))
    return Costos(
        ids=ids, tarifa=tarifa, tareas=tareas, registros=registros, gastos=gastos,
        contratos_total=sum((c.monto_total for c in contratos), CERO), pagos=pagos,
    )


# ---------- Avance esperado e histórico del alcance ----------
@dataclass
class _Unidad:
    """Un proyecto con etapas (el propio o cada subproyecto de un conjunto) y su peso en el alcance. En un conjunto,
    sus tareas generales son una unidad más (`fechas` presente): sin etapas, su plan sale de las fechas de cada tarea."""

    proyecto: Proyecto
    etapas: list[EtapaProyecto]
    tareas: list[ponderacion.TareaPeso]
    peso: Decimal
    fechas: dict[int, tuple[date | None, date | None]] | None = None


async def _unidades(db: AsyncSession, proyecto: Proyecto) -> list[_Unidad]:
    if proyecto.es_conjunto:
        hijos = [h for h in await db.scalars(select(Proyecto).where(Proyecto.id_proyecto_padre == proyecto.id_proyecto))
                 if h.estado_proyecto != EstadoProyecto.CANCELADO.value]
    else:
        hijos = [proyecto]
    if not hijos:
        return []
    ids = [h.id_proyecto for h in hijos]
    etapas: dict[int, list[EtapaProyecto]] = defaultdict(list)
    for e in await db.scalars(select(EtapaProyecto).where(EtapaProyecto.id_proyecto.in_(ids)).order_by(EtapaProyecto.orden_secuencia)):
        etapas[e.id_proyecto].append(e)
    from app.services.avance_service import tareas_ponderables

    tareas: dict[int, list[ponderacion.TareaPeso]] = defaultdict(list)
    for id_proyecto, t in await tareas_ponderables(db, ids):
        tareas[id_proyecto].append(t)
    con_horas = all(h.horas_presupuestadas for h in hijos)
    unidades = [
        _Unidad(h, etapas[h.id_proyecto], tareas[h.id_proyecto], Decimal(h.horas_presupuestadas) if con_horas else Decimal(1))
        for h in hijos
    ]
    if proyecto.es_conjunto:
        from app.services import conjunto_service

        generales = await conjunto_service.tareas_generales(db, proyecto.id_proyecto)
        _, peso = conjunto_service.peso_generales(hijos, generales)
        if peso:
            fechas = {i: (a, b) for i, a, b in await db.execute(
                select(Tarea.id_tarea, Tarea.fecha_inicio, Tarea.fecha_fin).where(Tarea.id_proyecto == proyecto.id_proyecto)
            )}
            unidades.append(_Unidad(proyecto, [], generales, peso, fechas))
    return unidades


def _promedio(valores: list[tuple[Decimal | None, Decimal]]) -> Decimal | None:
    utiles = [(v, w) for v, w in valores if v is not None]
    total = sum((w for _, w in utiles), CERO)
    return sum((v * w for v, w in utiles), CERO) / total if utiles and total else None


def _esperado_generales(u: _Unidad, dia: date, config: ConfiguracionLaboral) -> Decimal | None:
    """Lo que deberían llevar las generales: cada tarea avanza por días hábiles entre su inicio y su fin."""
    fechas = u.fechas or {}
    pesos = ponderacion.pesos_tareas(u.tareas)
    total, con_fechas = CERO, False
    for t in u.tareas:
        inicio, fin = fechas.get(t.id_tarea, (None, None))
        inicio, fin = inicio or fin, fin or inicio
        if inicio is None or fin is None:
            continue
        con_fechas = True
        if dia >= fin:
            fraccion = Decimal(1)
        elif dia < inicio:
            fraccion = CERO
        else:
            dias = calendario.dias_habiles_entre(config, inicio, fin)
            fraccion = Decimal(calendario.dias_habiles_entre(config, inicio, dia)) / dias if dias > 0 else Decimal(1)
        total += pesos[t.id_tarea] * fraccion
    return total * 100 if con_fechas else None


def _esperado(unidades: list[_Unidad], dia: date, config: ConfiguracionLaboral) -> Decimal | None:
    return _promedio([
        (_esperado_generales(u, dia, config) if u.fechas is not None else semaforo_service.avance_esperado(u.etapas, dia, config), u.peso)
        for u in unidades
    ])


def _orden_actual(u: _Unidad) -> int:
    return next((e.orden_secuencia for e in u.etapas if e.nombre_etapa == u.proyecto.etapa_actual), u.etapas[0].orden_secuencia if u.etapas else 1)


async def _inicios_reales(db: AsyncSession, unidades: list[_Unidad]) -> dict[int, date]:
    ids = [t.id_tarea for u in unidades for t in u.tareas]
    if not ids:
        return {}
    primeros = dict((await db.execute(
        select(RegistroHoras.id_tarea, func.min(RegistroHoras.fecha)).where(RegistroHoras.id_tarea.in_(ids)).group_by(RegistroHoras.id_tarea)
    )).all())
    inicios = dict((await db.execute(select(Tarea.id_tarea, Tarea.fecha_inicio).where(Tarea.id_tarea.in_(ids)))).all())
    return {i: min(d for d in (primeros.get(i), inicios.get(i)) if d is not None) for i in ids}


async def _finalizaciones(db: AsyncSession, unidades: list[_Unidad]) -> dict[int, date]:
    ids = [t.id_tarea for u in unidades for t in u.tareas if t.estado == EstadoTarea.FINALIZADO.value]
    if not ids:
        return {}
    filas = await db.execute(select(Tarea.id_tarea, Tarea.fecha_finalizacion, Tarea.fecha_fin).where(Tarea.id_tarea.in_(ids)))
    return {i: calendario.fecha_local(f) if f else fin for i, f, fin in filas}


def _avance_en(u: _Unidad, dia: date, inicios: dict[int, date], fines: dict[int, date]) -> Decimal:
    if u.fechas is None and u.proyecto.estado_proyecto == EstadoProyecto.FINALIZADO.value and u.proyecto.fecha_real_cierre and dia >= u.proyecto.fecha_real_cierre:
        return Decimal(100)
    estados = {}
    for t in u.tareas:
        if t.id_tarea in fines and fines[t.id_tarea] <= dia:
            estados[t.id_tarea] = EstadoTarea.FINALIZADO.value
        elif t.estado != EstadoTarea.PENDIENTE.value and inicios.get(t.id_tarea, dia + timedelta(days=1)) <= dia:
            estados[t.id_tarea] = EstadoTarea.EN_PROGRESO.value
    if u.fechas is not None:
        return ponderacion.avance_plano(u.tareas, estados)
    return ponderacion.avance([(e.orden_secuencia, e.horas_estimadas) for e in u.etapas], u.tareas, _orden_actual(u), estados)


# ---------- Presupuesto ----------
async def _presupuesto_de(db: AsyncSession, proyecto: Proyecto) -> tuple[Decimal | None, bool]:
    """(BAC aprobado, si hay presupuesto). Vive en el proyecto de primer nivel; un subproyecto no tiene."""
    if proyecto.id_proyecto_padre is not None:
        return None, False
    total = proyecto.presupuesto_total
    return total, total is not None


@dataclass
class Indicadores:
    bac: Decimal
    con_presupuesto: bool
    pv: Decimal
    ev: Decimal
    ac: Decimal
    esperado: Decimal | None
    real: Decimal
    cpi: Decimal | None
    spi: Decimal | None
    eac: Decimal | None


def _indices(bac: Decimal, pv: Decimal, ev: Decimal, ac: Decimal) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    cpi = (ev / ac).quantize(CENT) if ac > 0 else None
    spi = (ev / pv).quantize(CENT) if pv > 0 else None
    eac = _r(ac + (bac - ev) / cpi) if cpi else None
    return cpi, spi, eac


async def indicadores(
    db: AsyncSession, proyecto: Proyecto, *, hoy: date | None = None, config: ConfiguracionLaboral | None = None,
    datos: Costos | None = None,
) -> Indicadores:
    hoy = hoy or calendario.hoy()
    config = config or await configuracion_service.obtener(db)
    datos = datos or await costos(db, proyecto)
    aprobado, con_presupuesto = await _presupuesto_de(db, proyecto)
    bac = aprobado if aprobado else datos.plan_total
    unidades = await _unidades(db, proyecto)
    esperado = _esperado(unidades, hoy, config)
    esperado = esperado.quantize(CENT) if esperado is not None else None
    real = proyecto.porcentaje_avance
    ev = _r(bac * real / 100)
    pv = _r(bac * esperado / 100) if esperado is not None else ev
    ac = _r(datos.real_total(hoy))
    cpi, spi, eac = _indices(bac, pv, ev, ac)
    return Indicadores(bac=_r(bac), con_presupuesto=con_presupuesto and bool(aprobado), pv=pv, ev=ev, ac=ac,
                       esperado=esperado, real=real, cpi=cpi, spi=spi if esperado is not None else None, eac=eac)


# ---------- Permisos ----------
async def _proyecto(db: AsyncSession, id_proyecto: int) -> Proyecto:
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    return proyecto


async def _visible(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    return await _proyecto(db, id_proyecto)


async def _gestionable(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    proyecto = await _visible(db, actor, id_proyecto)
    exigir(actor.ve_costos and actor.gestiona_proyecto(proyecto), MSG_GESTION)
    if EstadoProyecto(proyecto.estado_proyecto) in (EstadoProyecto.FINALIZADO, EstadoProyecto.CANCELADO):
        raise BusinessRuleError(f"El proyecto está '{proyecto.estado_proyecto}': sus finanzas ya no admiten cambios")
    return proyecto


# ---------- Valor ganado ----------
def _semanas(desde: date, hasta: date) -> list[date]:
    lunes = desde - timedelta(days=desde.weekday())
    puntos = []
    while lunes <= hasta and len(puntos) < 156:
        puntos.append(lunes)
        lunes += timedelta(weeks=1)
    return puntos


async def valor_ganado(db: AsyncSession, actor: Actor, id_proyecto: int) -> ValorGanado:
    proyecto = await _visible(db, actor, id_proyecto)
    hoy = calendario.hoy()
    config = await configuracion_service.obtener(db)
    datos = await costos(db, proyecto)
    ind = await indicadores(db, proyecto, hoy=hoy, config=config, datos=datos)
    unidades = await _unidades(db, proyecto)
    inicios, fines = await _inicios_reales(db, unidades), await _finalizaciones(db, unidades)

    fechas_inicio = [d for d in [proyecto.fecha_inicio, *(t.inicio for t in datos.tareas)] if d]
    fechas_fin = [d for d in [proyecto.fecha_comprometida, proyecto.fecha_proyectada, hoy, *(t.fin for t in datos.tareas)] if d]
    curva: list[PuntoCurva] = []
    if fechas_inicio:
        for dia in _semanas(min(fechas_inicio), max(fechas_fin)):
            esperado = _esperado(unidades, dia, config) or CERO
            pasado = dia <= hoy
            ev = _promedio([(_avance_en(u, dia, inicios, fines), u.peso) for u in unidades]) if pasado else None
            curva.append(PuntoCurva(
                fecha=dia, pv=_r(ind.bac * esperado / 100),
                ev=_r(ind.bac * (ev or CERO) / 100) if pasado else None,
                ac=_r(datos.real_total(dia)) if pasado else None,
            ))
        curva = [p for p in curva if p.fecha != hoy] + [PuntoCurva(fecha=hoy, pv=ind.pv, ev=ind.ev, ac=ind.ac)]
        curva.sort(key=lambda p: p.fecha)

    bac, pv, ev, ac, eac = ind.bac, ind.pv, ind.ev, ind.ac, ind.eac
    etc = _r(eac - ac) if eac is not None else None
    vac = _r(bac - eac) if eac is not None else None
    tcpi = ((bac - ev) / (bac - ac)).quantize(CENT) if bac - ac > 0 else None
    unidad = "$"
    if not actor.ve_costos:
        # Sin montos: todo en % del BAC.
        unidad = "%"
        a_pct = (lambda v: None if v is None else (_r(v * 100 / bac) if bac else CERO))
        bac, pv, ev, ac, eac, etc, vac = Decimal(100), a_pct(pv), a_pct(ev), a_pct(ac), a_pct(eac), a_pct(etc), a_pct(vac)
        curva = [PuntoCurva(fecha=p.fecha, pv=a_pct(p.pv), ev=a_pct(p.ev), ac=a_pct(p.ac)) for p in curva]
    return ValorGanado(
        unidad=unidad, con_presupuesto=ind.con_presupuesto, bac=bac, pv=pv, ev=ev, ac=ac, cv=_r(ev - ac), sv=_r(ev - pv),
        cpi=ind.cpi, spi=ind.spi, eac=eac, etc=etc, vac=vac, tcpi=tcpi, avance_real=ind.real,
        avance_esperado=ind.esperado if ind.esperado is not None else ind.real,
        semaforo_costo=Semaforo(proyecto.semaforo_costo) if proyecto.semaforo_costo else None,
        semaforo_costo_motivo=proyecto.semaforo_costo_motivo, curva=curva,
    )


# ---------- Presupuesto ----------
async def presupuesto(db: AsyncSession, actor: Actor, id_proyecto: int) -> PresupuestoRead:
    proyecto = await _visible(db, actor, id_proyecto)
    exigir(actor.ve_costos, MSG_COSTOS)
    hoy = calendario.hoy()
    datos = await costos(db, proyecto)
    propio = proyecto.id_proyecto_padre is None
    return PresupuestoRead(
        id_proyecto=id_proyecto,
        presupuesto_mano_obra=proyecto.presupuesto_mano_obra if propio else None,
        presupuesto_proveedores=proyecto.presupuesto_proveedores if propio else None,
        presupuesto_otros=proyecto.presupuesto_otros if propio else None,
        presupuesto_total=proyecto.presupuesto_total if propio else None,
        incluye_subproyectos=proyecto.es_conjunto,
        partidas=[
            PartidaRead(partida=PartidaPresupuesto.MANO_OBRA, presupuesto=proyecto.presupuesto_mano_obra if propio else None,
                        planeado=_r(datos.plan_mano_obra), ejercido=_r(datos.real_mano_obra(hoy))),
            PartidaRead(partida=PartidaPresupuesto.PROVEEDORES, presupuesto=proyecto.presupuesto_proveedores if propio else None,
                        planeado=_r(datos.contratos_total), ejercido=_r(datos.real_proveedores(hoy))),
            PartidaRead(partida=PartidaPresupuesto.OTROS, presupuesto=proyecto.presupuesto_otros if propio else None,
                        planeado=_r(datos.plan_gastos), ejercido=_r(datos.real_gastos(hoy))),
        ],
    )


async def fijar_presupuesto(db: AsyncSession, actor: Actor, id_proyecto: int, data: PresupuestoIn) -> PresupuestoRead:
    proyecto = await _gestionable(db, actor, id_proyecto)
    if proyecto.id_proyecto_padre is not None:
        raise BusinessRuleError("El presupuesto en dinero se define en el proyecto conjunto")
    cambios = data.model_dump(exclude_unset=True)
    antes = {c: str(getattr(proyecto, c)) for c in cambios}
    for campo, valor in cambios.items():
        setattr(proyecto, campo, valor)
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion="edicion",
        resumen="Presupuesto actualizado", cambios={c: [antes[c], str(v)] for c, v in cambios.items()},
    )
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    return await presupuesto(db, actor, id_proyecto)


# ---------- Gastos ----------
async def listar_gastos(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[GastoRead]:
    proyecto = await _visible(db, actor, id_proyecto)
    exigir(actor.ve_costos, MSG_COSTOS)
    ids = await alcance(db, proyecto)
    filas = await db.scalars(select(GastoProyecto).where(GastoProyecto.id_proyecto.in_(ids)).order_by(GastoProyecto.fecha.desc()))
    return [GastoRead.model_validate(g) for g in filas]


async def _gasto(db: AsyncSession, id_proyecto: int, id_gasto: int) -> GastoProyecto:
    gasto = await db.get(GastoProyecto, id_gasto)
    if gasto is None or gasto.id_proyecto != id_proyecto:
        raise NotFoundError(f"El gasto {id_gasto} no existe en el proyecto {id_proyecto}")
    return gasto


async def crear_gasto(db: AsyncSession, actor: Actor, id_proyecto: int, data: GastoIn) -> GastoRead:
    proyecto = await _gestionable(db, actor, id_proyecto)
    gasto = GastoProyecto(id_proyecto=id_proyecto, **{**data.model_dump(), "categoria": data.categoria.value})
    db.add(gasto)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Gasto «{data.concepto}» ({data.categoria.value}) por ${data.monto:,.2f}")
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    return GastoRead.model_validate(gasto)


async def actualizar_gasto(db: AsyncSession, actor: Actor, id_proyecto: int, id_gasto: int, data: GastoUpdate) -> GastoRead:
    proyecto = await _gestionable(db, actor, id_proyecto)
    gasto = await _gasto(db, id_proyecto, id_gasto)
    cambios = data.model_dump(exclude_unset=True)
    antes = {c: getattr(gasto, c) for c in cambios}
    for campo, valor in cambios.items():
        if valor is None and campo != "nota":
            raise BusinessRuleError(f"{campo} no puede ser nulo")
        setattr(gasto, campo, valor.value if hasattr(valor, "value") else valor)
    diff = auditoria_service.diferencias(antes, {c: getattr(gasto, c) for c in cambios})
    if diff:
        auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion", cambios=diff,
                                    resumen=f"Editó el gasto «{gasto.concepto}»: {', '.join(diff)}")
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    return GastoRead.model_validate(gasto)


async def eliminar_gasto(db: AsyncSession, actor: Actor, id_proyecto: int, id_gasto: int) -> None:
    proyecto = await _gestionable(db, actor, id_proyecto)
    gasto = await _gasto(db, id_proyecto, id_gasto)
    await db.delete(gasto)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Eliminó el gasto «{gasto.concepto}»")
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()


# ---------- Flujo de caja ----------
def _mes(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


async def flujo_caja(db: AsyncSession, actor: Actor, id_proyecto: int) -> FlujoCaja:
    proyecto = await _visible(db, actor, id_proyecto)
    exigir(actor.ve_costos, MSG_COSTOS)
    config = await configuracion_service.obtener(db)
    datos = await costos(db, proyecto)
    plan: dict[str, list[Decimal]] = defaultdict(lambda: [CERO, CERO, CERO])
    real: dict[str, list[Decimal]] = defaultdict(lambda: [CERO, CERO, CERO])

    for t in datos.tareas:
        monto = t.horas * datos.costo_hora(t.id_usuario)
        if not monto:
            continue
        dias = [t.inicio + timedelta(days=i) for i in range((t.fin - t.inicio).days + 1)]
        habiles = [d for d in dias if calendario.es_habil(config, d)] or dias
        for d in habiles:
            plan[_mes(d)][0] += monto / len(habiles)
    for _, u, f, h in datos.registros:
        real[_mes(f)][0] += h * datos.costo_hora(u)
    for p in datos.pagos:
        if p.programada:
            plan[_mes(p.programada)][1] += p.monto
        if p.pagado:
            real[_mes(p.pagado)][1] += p.monto
    for g in datos.gastos:
        plan[_mes(g.fecha)][2] += g.monto
        if g.pagado:
            real[_mes(g.fecha)][2] += g.monto

    meses = sorted(set(plan) | set(real))
    if meses:  # meses intermedios sin movimientos también se muestran
        a, b = meses[0], meses[-1]
        y, m = int(a[:4]), int(a[5:])
        meses = []
        while f"{y:04d}-{m:02d}" <= b:
            meses.append(f"{y:04d}-{m:02d}")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    acum_plan = acum_real = CERO
    filas = []
    for mes in meses:
        pm, pp, pg = (_r(v) for v in plan[mes])
        rm, rp, rg = (_r(v) for v in real[mes])
        acum_plan += pm + pp + pg
        acum_real += rm + rp + rg
        filas.append(MesFlujo(mes=mes, plan_mano_obra=pm, plan_proveedores=pp, plan_gastos=pg, real_mano_obra=rm,
                              real_proveedores=rp, real_gastos=rg, plan_acumulado=acum_plan, real_acumulado=acum_real))
    return FlujoCaja(meses=filas, presupuesto_total=proyecto.presupuesto_total if proyecto.id_proyecto_padre is None else None)
