"""Costo de un proyecto, calculado al momento (no se guarda): sigue solo a las tareas y los recursos que se agregan o
quitan.

Algoritmo actual: por colaborador, la suma de las horas de sus tareas en el proyecto × su costo por hora.
- Planeado: todas las tareas (horas estimadas).
- Ejercido: las horas registradas (registro de horas), estén o no finalizadas las tareas.
- Quien tiene horas pero no costo por hora suma horas y no monto (`personas_sin_tarifa`).
- Las personas asignadas sin tareas aparecen con 0 h, para ver a todo el equipo.

Un conjunto suma sus tareas generales y las de todos sus subproyectos.

Proveedores: sus tareas no llevan horas (no entran aquí); su costo es el monto de su contrato (planeado) y lo pagado
(ejercido). Los contratos viven en el proyecto de primer nivel, así que solo cuentan en él.

Gastos (licencias, infraestructura, servicios): planeado = todos; ejercido = los pagados. Se suman al total como los
contratos."""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.control import GastoProyecto, RegistroHoras
from app.models.operacion import EtapaProyecto, Tarea
from app.models.organizacion import Usuario
from app.models.proyecto import Proyecto
from app.models.tablas_uniones import AsignacionRecurso
from app.schemas.proyecto import CostoColaborador, CostoContrato, CostoEtapa, CostoProyecto
from app.services import contrato_service

CERO = Decimal("0.00")


def _monto(horas: Decimal, costo_hora: Decimal | None) -> Decimal | None:
    return None if costo_hora is None else (horas * costo_hora).quantize(Decimal("0.01"))


def _suma(montos: list[Decimal | None]) -> Decimal:
    return sum((m for m in montos if m is not None), CERO)


async def calcular(db: AsyncSession, proyecto: Proyecto, *, ve_montos: bool) -> CostoProyecto:
    ids = [proyecto.id_proyecto]
    if proyecto.es_conjunto:
        ids += list(await db.scalars(select(Proyecto.id_proyecto).where(Proyecto.id_proyecto_padre == proyecto.id_proyecto)))

    tareas = (await db.execute(
        select(Tarea.id_usuario, Tarea.id_proyecto, Tarea.id_etapa, Tarea.horas_asignadas)
        .where(Tarea.id_proyecto.in_(ids), Tarea.id_proveedor.is_(None))
    )).all()
    registradas = (await db.execute(
        select(RegistroHoras.id_usuario, Tarea.id_proyecto, Tarea.id_etapa, func.sum(RegistroHoras.horas))
        .join(Tarea, Tarea.id_tarea == RegistroHoras.id_tarea)
        .where(Tarea.id_proyecto.in_(ids))
        .group_by(RegistroHoras.id_usuario, Tarea.id_proyecto, Tarea.id_etapa)
    )).all()
    asignados = set(await db.scalars(select(AsignacionRecurso.id_usuario).where(AsignacionRecurso.id_proyecto.in_(ids))))

    # Por colaborador y por (proyecto, etapa): [planeadas, ejercidas] y, por colaborador, cuántas tareas.
    horas_persona: dict[int, list[Decimal]] = defaultdict(lambda: [CERO, CERO])
    horas_etapa: dict[tuple[int, int | None], list[Decimal]] = defaultdict(lambda: [CERO, CERO])
    persona_etapa: dict[tuple[int, int | None, int], Decimal] = defaultdict(lambda: CERO)
    num_tareas: dict[int, int] = defaultdict(int)
    for id_usuario, id_proyecto, id_etapa, estimadas in tareas:
        for acumulado in (horas_persona[id_usuario], horas_etapa[(id_proyecto, id_etapa)]):
            acumulado[0] += estimadas
        persona_etapa[(id_proyecto, id_etapa, id_usuario)] += estimadas
        num_tareas[id_usuario] += 1
    for id_usuario, id_proyecto, id_etapa, horas in registradas:
        for acumulado in (horas_persona[id_usuario], horas_etapa[(id_proyecto, id_etapa)]):
            acumulado[1] += horas

    ids_personas = set(horas_persona) | asignados
    personas = {
        u.id_usuario: u for u in await db.scalars(select(Usuario).where(Usuario.id_usuario.in_(ids_personas)))
    } if ids_personas else {}
    tarifa = {i: (u.costo_hora if ve_montos else None) for i, u in personas.items()}

    por_colaborador = []
    for i in ids_personas:
        planeadas, ejercidas = horas_persona.get(i, (CERO, CERO))
        por_colaborador.append(CostoColaborador(
            id_usuario=i, nombre=personas[i].nombre, tipo_recurso=personas[i].tipo_recurso, asignado=i in asignados,
            num_tareas=num_tareas.get(i, 0), horas_planeadas=planeadas, horas_ejercidas=ejercidas, costo_hora=tarifa[i],
            monto_planeado=_monto(planeadas, tarifa[i]), monto_ejercido=_monto(ejercidas, tarifa[i]),
        ))
    por_colaborador.sort(key=lambda c: (-c.horas_planeadas, c.nombre))

    # Etapas en su orden (las del conjunto y luego por subproyecto); las tareas generales sin etapa van primero.
    etapas = list(await db.scalars(
        select(EtapaProyecto).where(EtapaProyecto.id_proyecto.in_(ids))
        .order_by(EtapaProyecto.id_proyecto, EtapaProyecto.orden_secuencia)
    ))
    departamento = dict((await db.execute(select(Proyecto.id_proyecto, Proyecto.departamento).where(Proyecto.id_proyecto.in_(ids)))).all())
    grupos = ([(proyecto.id_proyecto, None, "Tareas generales")] if proyecto.es_conjunto else []) + [
        (e.id_proyecto, e.id_etapa, f"{departamento[e.id_proyecto] or 'General'} · {e.nombre_etapa}" if proyecto.es_conjunto else e.nombre_etapa)
        for e in etapas
    ]
    monto_etapa: dict[tuple[int, int | None], Decimal] = defaultdict(lambda: CERO)
    for (id_proyecto, id_etapa, id_usuario), horas in persona_etapa.items():
        monto_etapa[(id_proyecto, id_etapa)] += _monto(horas, tarifa.get(id_usuario)) or CERO
    por_etapa = []
    for id_proyecto, id_etapa, nombre in grupos:
        planeadas, ejercidas = horas_etapa.get((id_proyecto, id_etapa), (CERO, CERO))
        if id_etapa is None and not planeadas:
            continue
        por_etapa.append(CostoEtapa(
            id_proyecto=id_proyecto, id_etapa=id_etapa, nombre=nombre, horas_planeadas=planeadas, horas_ejercidas=ejercidas,
            monto_planeado=monto_etapa[(id_proyecto, id_etapa)] if ve_montos else None,
        ))

    contratos = await contrato_service.montos(db, proyecto.id_proyecto)
    gastos = list(await db.scalars(select(GastoProyecto).where(GastoProyecto.id_proyecto.in_(ids))))
    monto_gastos = sum((g.monto for g in gastos), CERO)
    monto_gastos_pagado = sum((g.monto for g in gastos if g.pagado), CERO)
    monto_planeado = _suma([c.monto_planeado for c in por_colaborador])
    monto_ejercido = _suma([c.monto_ejercido for c in por_colaborador])
    monto_contratos = sum((total for _, total, _ in contratos), CERO)
    monto_pagado = sum((pagado for _, _, pagado in contratos), CERO)
    solo_gestion = (lambda v: v) if ve_montos else (lambda _: None)

    return CostoProyecto(
        ve_montos=ve_montos,
        horas_planeadas=sum((c.horas_planeadas for c in por_colaborador), CERO),
        horas_ejercidas=sum((c.horas_ejercidas for c in por_colaborador), CERO),
        monto_planeado=solo_gestion(monto_planeado),
        monto_ejercido=solo_gestion(monto_ejercido),
        contratos=[
            CostoContrato(nombre_proveedor=nombre, monto_total=solo_gestion(total), monto_pagado=solo_gestion(pagado))
            for nombre, total, pagado in contratos
        ],
        monto_contratos=solo_gestion(monto_contratos),
        monto_contratos_pagado=solo_gestion(monto_pagado),
        monto_gastos=solo_gestion(monto_gastos),
        monto_gastos_pagado=solo_gestion(monto_gastos_pagado),
        monto_total_planeado=solo_gestion(monto_planeado + monto_contratos + monto_gastos),
        monto_total_ejercido=solo_gestion(monto_ejercido + monto_pagado + monto_gastos_pagado),
        personas_sin_tarifa=sum(1 for c in por_colaborador if ve_montos and c.costo_hora is None and c.horas_planeadas > 0),
        por_colaborador=por_colaborador,
        por_etapa=por_etapa,
    )
