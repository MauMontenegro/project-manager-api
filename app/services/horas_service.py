"""Registro de horas: lo que cada persona trabaja en sus tareas, por día.

- `tarea.horas_reales` es siempre la suma de sus registros (nula si no tiene).
- La persona registra las suyas; el Gerente de su departamento o el Administrador también pueden hacerlo.
- No se registran horas en tareas de proveedores (se pagan por contrato) ni en proyectos completados o cancelados, ni
  en días futuros.
- Finalizar una tarea con horas reales mayores a lo registrado agrega la diferencia como registro (hasta 24 h por
  día, hacia atrás desde el día en que se finaliza); menores, se rechaza: hay que corregir los registros.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.control import RegistroHoras
from app.models.enums import EstadoProyecto, EstadoTarea
from app.models.operacion import Tarea
from app.models.organizacion import Usuario
from app.models.proyecto import Proyecto
from app.schemas.control import DiaResumen, FilaSemanaHoras, RegistroHorasRead, ResumenHoras, SemanaHoras, SemanaHorasIn, TareaResumen
from app.services import calendario, configuracion_service, recurrente_service, semaforo_service, visibilidad

CERO = Decimal("0.00")
MAX_DIA = Decimal(24)
MSG_GESTION = "Solo la persona, el Gerente de su departamento o el Administrador registran sus horas"
CERRADOS = (EstadoProyecto.COMPLETADO.value, EstadoProyecto.CANCELADO.value)


def lunes_de(dia: date) -> date:
    return dia - timedelta(days=dia.weekday())


async def _persona(db: AsyncSession, actor: Actor, id_usuario: int | None) -> Usuario:
    id_usuario = id_usuario or actor.id_usuario
    if id_usuario is None:
        raise BusinessRuleError("Indica la persona (id_usuario)")
    persona = await db.get(Usuario, id_usuario)
    if persona is None:
        raise NotFoundError(f"Usuario con id {id_usuario} no existe")
    exigir(recurrente_service.gestiona_persona(actor, persona), MSG_GESTION)
    return persona


async def sincronizar_reales(db: AsyncSession, ids_tareas: set[int]) -> None:
    """`horas_reales` = suma de registros de cada tarea."""
    if not ids_tareas:
        return
    await db.flush()
    sumas = dict((await db.execute(
        select(RegistroHoras.id_tarea, func.sum(RegistroHoras.horas)).where(RegistroHoras.id_tarea.in_(ids_tareas)).group_by(RegistroHoras.id_tarea)
    )).all())
    for tarea in await db.scalars(select(Tarea).where(Tarea.id_tarea.in_(ids_tareas))):
        tarea.horas_reales = sumas.get(tarea.id_tarea)


async def semana(db: AsyncSession, actor: Actor, id_usuario: int | None, dia: date | None) -> SemanaHoras:
    persona = await _persona(db, actor, id_usuario)
    lunes = lunes_de(dia or calendario.hoy())
    domingo = lunes + timedelta(days=6)
    dias = [lunes + timedelta(days=i) for i in range(7)]

    en_semana = select(RegistroHoras.id_tarea).where(
        RegistroHoras.id_usuario == persona.id_usuario, RegistroHoras.fecha.between(lunes, domingo)
    )
    tareas = list(await db.scalars(
        select(Tarea).outerjoin(Proyecto, Proyecto.id_proyecto == Tarea.id_proyecto)
        .where(
            Tarea.id_usuario == persona.id_usuario, Tarea.id_proveedor.is_(None), Tarea.fecha_inicio <= domingo,
            or_(
                Tarea.id_tarea.in_(en_semana),
                # Abiertas, incluidas las vencidas de las últimas cuatro semanas.
                (Tarea.estado != EstadoTarea.FINALIZADO.value) & (Tarea.fecha_fin >= lunes - timedelta(days=28)),
                Tarea.fecha_finalizacion >= lunes,
            ),
            or_(Proyecto.id_proyecto.is_(None), Proyecto.estado_proyecto.not_in(CERRADOS)) | Tarea.id_tarea.in_(en_semana),
        )
        .options(selectinload(Tarea.proyecto))
        .order_by(Tarea.id_proyecto.is_(None), Tarea.fecha_fin)
    ))
    ids = [t.id_tarea for t in tareas]
    registros: dict[int, dict[date, Decimal]] = defaultdict(dict)
    totales: dict[int, Decimal] = {}
    if ids:
        for r in await db.scalars(select(RegistroHoras).where(
            RegistroHoras.id_tarea.in_(ids), RegistroHoras.id_usuario == persona.id_usuario, RegistroHoras.fecha.between(lunes, domingo)
        )):
            registros[r.id_tarea][r.fecha] = r.horas
        totales = dict((await db.execute(
            select(RegistroHoras.id_tarea, func.sum(RegistroHoras.horas)).where(RegistroHoras.id_tarea.in_(ids)).group_by(RegistroHoras.id_tarea)
        )).all())
    filas = [
        FilaSemanaHoras(
            id_tarea=t.id_tarea, titulo=t.titulo, id_proyecto=t.id_proyecto,
            nombre_proyecto=t.proyecto.nombre_proyecto if t.proyecto else None, recurrente=t.id_recurrente is not None, soporte=t.soporte,
            estado=t.estado, horas_asignadas=t.horas_asignadas, horas_registradas=totales.get(t.id_tarea, CERO),
            fecha_inicio=t.fecha_inicio, fecha_fin=t.fecha_fin, horas=registros.get(t.id_tarea, {}),
        )
        for t in tareas
    ]
    return SemanaHoras(
        id_usuario=persona.id_usuario, semana=lunes, dias=dias, filas=filas,
        total=sum((h for f in filas for h in f.horas.values()), CERO), capacidad=persona.capacidad_horas_semanales,
    )


async def guardar_semana(db: AsyncSession, actor: Actor, data: SemanaHorasIn) -> SemanaHoras:
    persona = await _persona(db, actor, data.id_usuario)
    hoy = calendario.hoy()
    ids = {c.id_tarea for c in data.celdas}
    tareas = {t.id_tarea: t for t in await db.scalars(
        select(Tarea).where(Tarea.id_tarea.in_(ids)).options(selectinload(Tarea.proyecto))
    )} if ids else {}
    for c in data.celdas:
        tarea = tareas.get(c.id_tarea)
        if tarea is None or tarea.id_usuario != persona.id_usuario:
            raise BusinessRuleError(f"La tarea {c.id_tarea} no está asignada a {persona.nombre}")
        if tarea.id_proveedor is not None:
            raise BusinessRuleError("Las tareas de un proveedor no registran horas: se pagan por contrato")
        if tarea.proyecto is not None and tarea.proyecto.estado_proyecto in CERRADOS:
            raise BusinessRuleError(f"El proyecto de «{tarea.titulo}» está '{tarea.proyecto.estado_proyecto}'")
        if c.fecha > hoy:
            raise BusinessRuleError("No se registran horas en días futuros")

    existentes = {
        (r.id_tarea, r.fecha): r for r in await db.scalars(select(RegistroHoras).where(
            RegistroHoras.id_tarea.in_(ids), RegistroHoras.id_usuario == persona.id_usuario,
            RegistroHoras.fecha.in_({c.fecha for c in data.celdas}),
        ))
    } if ids else {}
    for c in data.celdas:
        actual = existentes.get((c.id_tarea, c.fecha))
        if c.horas <= 0:
            if actual is not None:
                await db.delete(actual)
        elif actual is not None:
            actual.horas = c.horas
        else:
            db.add(RegistroHoras(id_tarea=c.id_tarea, id_usuario=persona.id_usuario, fecha=c.fecha, horas=c.horas))
    await db.flush()
    excedidos = (await db.execute(
        select(RegistroHoras.fecha, func.sum(RegistroHoras.horas)).where(
            RegistroHoras.id_usuario == persona.id_usuario, RegistroHoras.fecha.in_({c.fecha for c in data.celdas})
        ).group_by(RegistroHoras.fecha).having(func.sum(RegistroHoras.horas) > MAX_DIA)
    )).all()
    if excedidos:
        raise BusinessRuleError(f"El {excedidos[0][0]:%d/%m/%Y} suma {excedidos[0][1]} h: no puede pasar de 24 h en un día")
    await sincronizar_reales(db, ids)
    for proyecto in {t.proyecto.id_proyecto: t.proyecto for t in tareas.values() if t.proyecto}.values():
        await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    semanas = {lunes_de(c.fecha) for c in data.celdas} or {lunes_de(hoy)}
    return await semana(db, actor, persona.id_usuario, min(semanas))


async def de_tarea(db: AsyncSession, actor: Actor, id_tarea: int) -> list[RegistroHorasRead]:
    await visibilidad.exigir_tarea(db, actor, id_tarea)
    filas = await db.scalars(select(RegistroHoras).where(RegistroHoras.id_tarea == id_tarea).order_by(RegistroHoras.fecha.desc()))
    return [RegistroHorasRead.model_validate(r) for r in filas]


async def ajustar_al_finalizar(db: AsyncSession, tarea: Tarea, horas_reales: Decimal) -> None:
    """Las horas reales capturadas al finalizar se concilian con el registro (ver docstring del módulo)."""
    await db.flush()
    registradas = await db.scalar(
        select(func.coalesce(func.sum(RegistroHoras.horas), 0)).where(RegistroHoras.id_tarea == tarea.id_tarea)
    ) or CERO
    if horas_reales < registradas:
        raise BusinessRuleError(
            f"Ya hay {registradas} h registradas en «{tarea.titulo}»: corrige el registro de horas para capturar menos"
        )
    faltan = horas_reales - registradas
    dia = calendario.hoy()
    ocupadas = dict((await db.execute(
        select(RegistroHoras.fecha, func.sum(RegistroHoras.horas))
        .where(RegistroHoras.id_usuario == tarea.id_usuario, RegistroHoras.fecha <= dia, RegistroHoras.fecha > dia - timedelta(days=60))
        .group_by(RegistroHoras.fecha)
    )).all())
    propios = {r.fecha: r for r in await db.scalars(select(RegistroHoras).where(RegistroHoras.id_tarea == tarea.id_tarea, RegistroHoras.id_usuario == tarea.id_usuario))}
    while faltan > 0:
        libre = MAX_DIA - ocupadas.get(dia, CERO)
        if libre > 0:
            horas = min(libre, faltan)
            if dia in propios:
                propios[dia].horas += horas
            else:
                db.add(RegistroHoras(id_tarea=tarea.id_tarea, id_usuario=tarea.id_usuario, fecha=dia, horas=horas,
                                     nota="Registradas al finalizar la tarea"))
            faltan -= horas
        dia -= timedelta(days=1)
    tarea.horas_reales = horas_reales if horas_reales > 0 else None


MAX_DIAS_RESUMEN = 366


async def resumen(db: AsyncSession, actor: Actor, id_usuario: int | None, desde: date, hasta: date) -> ResumenHoras:
    """Horas registradas por día y por tarea en el periodo, las tareas que terminó en él y su capacidad (la semanal
    prorrateada por las horas de jornada del calendario laboral)."""
    if hasta < desde:
        raise BusinessRuleError("El fin del periodo no puede ser anterior al inicio")
    if (hasta - desde).days >= MAX_DIAS_RESUMEN:
        raise BusinessRuleError(f"El periodo no puede pasar de {MAX_DIAS_RESUMEN} días")
    persona = await _persona(db, actor, id_usuario)
    config = await configuracion_service.obtener(db)
    hoy = calendario.hoy()

    por_dia: dict[date, Decimal] = defaultdict(lambda: CERO)
    por_tarea: dict[int, Decimal] = defaultdict(lambda: CERO)
    for r in await db.scalars(select(RegistroHoras).where(
        RegistroHoras.id_usuario == persona.id_usuario, RegistroHoras.fecha.between(desde, hasta)
    )):
        por_dia[r.fecha] += r.horas
        por_tarea[r.id_tarea] += r.horas

    tz = calendario.zona()
    inicio = datetime.combine(desde, time.min, tz)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tz)
    tareas = list(await db.scalars(
        select(Tarea).options(selectinload(Tarea.proyecto), selectinload(Tarea.empresa))
        .where(Tarea.id_usuario == persona.id_usuario, or_(
            Tarea.id_tarea.in_(list(por_tarea)),
            (Tarea.fecha_finalizacion >= inicio) & (Tarea.fecha_finalizacion < fin),
        ))
    ))
    # Las de proyectos que quien consulta no ve no se detallan (sus horas sí cuentan en el total).
    if persona.id_usuario != actor.id_usuario:
        ocultos = {t.id_proyecto for t in tareas if t.id_proyecto and not await visibilidad.puede_ver(db, actor, t.id_proyecto)}
        tareas = [t for t in tareas if t.id_proyecto not in ocultos]

    def finalizada_en(t: Tarea) -> bool:
        return t.fecha_finalizacion is not None and desde <= calendario.fecha_local(t.fecha_finalizacion) <= hasta

    filas = sorted((
        TareaResumen(
            id_tarea=t.id_tarea, titulo=t.titulo,
            tipo="Soporte" if t.soporte else "Recurrente" if t.id_recurrente is not None else "Proyecto",
            id_proyecto=t.id_proyecto, nombre_proyecto=t.proyecto.nombre_proyecto if t.proyecto else None,
            nombre_empresa=t.empresa.nombre_empresa if t.empresa else None, estado=t.estado,
            horas=por_tarea.get(t.id_tarea, CERO), fecha_finalizacion=t.fecha_finalizacion, finalizada_en_periodo=finalizada_en(t),
        ) for t in tareas
    ), key=lambda f: (-f.horas, f.titulo))

    dias = [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]
    jornadas = {d: calendario.horas_dia(config, d) for d in dias}
    # Jornada de una semana tipo (lunes a sábado), para prorratear la capacidad semanal.
    semana_tipo = config.horas_entre_semana * 5 + config.horas_sabado
    factor = persona.capacidad_horas_semanales / semana_tipo if semana_tipo else CERO
    return ResumenHoras(
        id_usuario=persona.id_usuario, desde=desde, hasta=hasta, total=sum(por_dia.values(), CERO),
        capacidad=round(sum(jornadas.values(), CERO) * factor, 2),
        capacidad_a_hoy=round(sum((h for d, h in jornadas.items() if d <= hoy), CERO) * factor, 2),
        dias=[DiaResumen(fecha=d, horas=por_dia.get(d, CERO), jornada=jornadas[d]) for d in dias],
        tareas=filas,
    )
