"""Seguimiento y valor: reporte de estatus semanal, business case con evaluación financiera, beneficios realizados,
cierre formal y lecciones aprendidas.

- Estatus: uno por proyecto y semana (se reemplaza al volver a guardarlo); lo escribe quien gestiona el proyecto y
  guarda una foto del avance, los semáforos y la fecha proyectada.
- Business case y beneficios: montos, solo Gerente y Administrador. Evaluación: inversión (capturada, presupuesto o
  costo planeado); beneficio anual neto = ahorro + costo evitado + ingreso − costo de operación; ROI, payback y
  relación beneficio/costo en el horizonte.
- Cierre: lista calculada (tareas, entregables, bloqueos, riesgos, cambios, pagos, lecciones). Con todo cumplido, el
  Product Owner (o quien gestiona, si es externo) registra la aceptación formal.
- Lecciones: las registra cualquiera que vea el proyecto; las borra quien lo gestiona.
"""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.control import BeneficioRealizado, LeccionAprendida, ReporteEstatus, Riesgo, SolicitudCambio
from app.models.enums import EstadoCambio, EstadoHito, EstadoRiesgo, EstadoTarea
from app.models.operacion import BloqueoInterrupcion, HitoEntregable, Tarea
from app.models.proveedor import ContratoProveedor
from app.models.proyecto import BusinessCase, Proyecto
from app.schemas.control import (
    AceptacionCierreIn, BeneficioIn, BeneficioRead, Beneficios, BusinessCaseIn, BusinessCaseRead, CierreRead,
    EvaluacionFinanciera, LeccionIn, LeccionRead, PuntoCierre, ReporteEstatusIn, ReporteEstatusRead,
)
from app.services import auditoria_service, calendario, finanzas_service, visibilidad

CERO = Decimal("0.00")
MSG_GESTION = "Solo el líder del proyecto, el Gerente de su departamento o el Administrador"
MSG_COSTOS = "Solo el Gerente o el Administrador ven y editan el business case"


async def _proyecto(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    return proyecto


# ---------- Estatus semanal ----------
async def listar_estatus(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[ReporteEstatusRead]:
    await _proyecto(db, actor, id_proyecto)
    filas = await db.scalars(select(ReporteEstatus).where(ReporteEstatus.id_proyecto == id_proyecto).order_by(ReporteEstatus.semana.desc()))
    return [ReporteEstatusRead.model_validate(r) for r in filas]


async def guardar_estatus(db: AsyncSession, actor: Actor, id_proyecto: int, data: ReporteEstatusIn) -> ReporteEstatusRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.gestiona_proyecto(proyecto), f"{MSG_GESTION} escriben su reporte de estatus")
    dia = data.semana or calendario.hoy()
    semana = dia - timedelta(days=dia.weekday())
    r = await db.scalar(select(ReporteEstatus).where(ReporteEstatus.id_proyecto == id_proyecto, ReporteEstatus.semana == semana))
    if r is None:
        r = ReporteEstatus(id_proyecto=id_proyecto, semana=semana)
        db.add(r)
    r.id_usuario, r.autor_nombre = actor.id_usuario, actor.nombre
    r.semaforo_lider = data.semaforo_lider.value
    r.logros, r.proximos_pasos = data.logros, data.proximos_pasos
    r.decisiones_requeridas, r.riesgos_problemas = data.decisiones_requeridas or None, data.riesgos_problemas or None
    r.porcentaje_avance, r.semaforo = proyecto.porcentaje_avance, proyecto.semaforo
    r.semaforo_costo, r.fecha_proyectada = proyecto.semaforo_costo, proyecto.fecha_proyectada
    r.fecha = calendario.ahora()
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Reporte de estatus de la semana del {semana:%d/%m/%Y} ({data.semaforo_lider.value})")
    await db.commit()
    await db.refresh(r)
    return ReporteEstatusRead.model_validate(r)


# ---------- Business case ----------
async def _evaluacion(db: AsyncSession, proyecto: Proyecto, bc: BusinessCase) -> EvaluacionFinanciera:
    if bc.inversion is not None:
        inversion, origen = bc.inversion, "Capturada"
    else:
        raiz = proyecto if proyecto.id_proyecto_padre is None else await db.get(Proyecto, proyecto.id_proyecto_padre)
        if raiz.presupuesto_total:
            inversion, origen = raiz.presupuesto_total, "Presupuesto"
        else:
            inversion, origen = (await finanzas_service.costos(db, proyecto)).plan_total, "Costo planeado"
    anual = bc.ahorro_anual + bc.costo_evitado_anual + bc.ingreso_anual - bc.costo_operacion_anual
    horizonte = anual * bc.horizonte_meses / 12
    return EvaluacionFinanciera(
        inversion=finanzas_service._r(inversion), inversion_origen=origen, beneficio_anual_neto=finanzas_service._r(anual),
        beneficio_horizonte=finanzas_service._r(horizonte),
        roi=((horizonte - inversion) / inversion * 100).quantize(Decimal("0.1")) if inversion > 0 else None,
        payback_meses=(inversion / (anual / 12)).quantize(Decimal("0.1")) if anual > 0 else None,
        relacion_beneficio_costo=(horizonte / inversion).quantize(Decimal("0.01")) if inversion > 0 else None,
    )


async def business_case(db: AsyncSession, actor: Actor, id_proyecto: int) -> BusinessCaseRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.ve_costos, MSG_COSTOS)
    bc = await db.scalar(select(BusinessCase).where(BusinessCase.id_proyecto == id_proyecto))
    if bc is None:
        return BusinessCaseRead(id_proyecto=id_proyecto, definido=False, evaluacion=None)
    datos = {c: getattr(bc, c) for c in BusinessCaseIn.model_fields}
    return BusinessCaseRead(id_proyecto=id_proyecto, definido=True, evaluacion=await _evaluacion(db, proyecto, bc), **datos)


async def guardar_business_case(db: AsyncSession, actor: Actor, id_proyecto: int, data: BusinessCaseIn) -> BusinessCaseRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.ve_costos and actor.gestiona_proyecto(proyecto), MSG_COSTOS)
    bc = await db.scalar(select(BusinessCase).where(BusinessCase.id_proyecto == id_proyecto))
    if bc is None:
        bc = BusinessCase(id_proyecto=id_proyecto)
        db.add(bc)
    for campo, valor in data.model_dump().items():
        setattr(bc, campo, valor)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion", resumen="Business case actualizado")
    await db.commit()
    return await business_case(db, actor, id_proyecto)


# ---------- Beneficios realizados ----------
async def beneficios(db: AsyncSession, actor: Actor, id_proyecto: int) -> Beneficios:
    await _proyecto(db, actor, id_proyecto)
    exigir(actor.ve_costos, MSG_COSTOS)
    registros = list(await db.scalars(select(BeneficioRealizado).where(BeneficioRealizado.id_proyecto == id_proyecto).order_by(BeneficioRealizado.periodo.desc())))
    bc = await db.scalar(select(BusinessCase).where(BusinessCase.id_proyecto == id_proyecto))
    mensual = ((bc.ahorro_anual + bc.costo_evitado_anual + bc.ingreso_anual - bc.costo_operacion_anual) / 12).quantize(Decimal("0.01")) if bc else None
    total = sum((r.monto for r in registros), CERO)
    meses = len({r.periodo for r in registros})
    return Beneficios(
        registros=[BeneficioRead.model_validate(r) for r in registros], estimado_mensual=mensual, realizado_total=total,
        meses_medidos=meses,
        cumplimiento=(total / (mensual * meses) * 100).quantize(Decimal("0.1")) if mensual and meses else None,
    )


async def registrar_beneficio(db: AsyncSession, actor: Actor, id_proyecto: int, data: BeneficioIn) -> Beneficios:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.ve_costos and actor.gestiona_proyecto(proyecto), MSG_COSTOS)
    db.add(BeneficioRealizado(id_proyecto=id_proyecto, periodo=data.periodo.replace(day=1), monto=data.monto,
                              descripcion=data.descripcion, registrado_por_nombre=actor.nombre))
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Registró un beneficio de ${data.monto:,.2f} ({data.periodo:%m/%Y})")
    await db.commit()
    return await beneficios(db, actor, id_proyecto)


async def eliminar_beneficio(db: AsyncSession, actor: Actor, id_proyecto: int, id_beneficio: int) -> None:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.ve_costos and actor.gestiona_proyecto(proyecto), MSG_COSTOS)
    b = await db.get(BeneficioRealizado, id_beneficio)
    if b is None or b.id_proyecto != id_proyecto:
        raise NotFoundError(f"El registro {id_beneficio} no existe en el proyecto {id_proyecto}")
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="baja",
                                resumen=f"Eliminó el beneficio de ${b.monto:,.2f} ({b.periodo:%m/%Y})")
    await db.delete(b)
    await db.commit()


# ---------- Cierre ----------
async def _puntos(db: AsyncSession, proyecto: Proyecto) -> list[PuntoCierre]:
    ids = await finanzas_service.alcance(db, proyecto)
    tareas = (await db.execute(select(func.count(), func.count().filter(Tarea.estado == EstadoTarea.FINALIZADO.value)).where(Tarea.id_proyecto.in_(ids)))).one()
    hitos = (await db.execute(select(func.count(), func.count().filter(HitoEntregable.estado_hito == EstadoHito.APROBADO.value)).where(HitoEntregable.id_proyecto.in_(ids)))).one()
    bloqueos = await db.scalar(select(func.count()).where(BloqueoInterrupcion.id_proyecto.in_(ids), BloqueoInterrupcion.fecha_fin_bloqueo.is_(None)))
    riesgos = await db.scalar(select(func.count()).where(Riesgo.id_proyecto.in_(ids), Riesgo.estado == EstadoRiesgo.ABIERTO.value))
    cambios = await db.scalar(select(func.count()).where(SolicitudCambio.id_proyecto.in_(ids), SolicitudCambio.estado == EstadoCambio.PROPUESTA.value))
    contratos = list(await db.scalars(select(ContratoProveedor).where(ContratoProveedor.id_proyecto.in_(ids)).options(selectinload(ContratoProveedor.pagos))))
    pagos = [p for c in contratos for p in c.pagos]
    pendientes_pago = sum(1 for p in pagos if p.fecha_pago is None)
    lecciones = await db.scalar(select(func.count()).where(LeccionAprendida.id_proyecto.in_(ids)))
    return [
        PuntoCierre(clave="tareas", etiqueta="Tareas finalizadas", cumplido=tareas[0] == tareas[1], detalle=f"{tareas[1]} de {tareas[0]}"),
        PuntoCierre(clave="entregables", etiqueta="Entregables aprobados por el Product Owner", cumplido=hitos[0] == hitos[1], detalle=f"{hitos[1]} de {hitos[0]}"),
        PuntoCierre(clave="bloqueos", etiqueta="Sin pausas abiertas", cumplido=not bloqueos, detalle=f"{bloqueos} abiertas" if bloqueos else "Ninguna"),
        PuntoCierre(clave="riesgos", etiqueta="Riesgos cerrados o materializados", cumplido=not riesgos, detalle=f"{riesgos} abiertos" if riesgos else "Ninguno abierto"),
        PuntoCierre(clave="cambios", etiqueta="Sin cambios por decidir", cumplido=not cambios, detalle=f"{cambios} propuestos" if cambios else "Ninguno"),
        PuntoCierre(clave="pagos", etiqueta="Pagos a proveedores liquidados", cumplido=not pendientes_pago,
                    detalle=f"{pendientes_pago} de {len(pagos)} sin pagar" if pendientes_pago else (f"{len(pagos)} pagados" if pagos else "Sin proveedores")),
        PuntoCierre(clave="lecciones", etiqueta="Lecciones aprendidas registradas", cumplido=bool(lecciones), detalle=f"{lecciones} registradas"),
    ]


async def cierre(db: AsyncSession, actor: Actor, id_proyecto: int) -> CierreRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    puntos = await _puntos(db, proyecto)
    return CierreRead(
        puntos=puntos, listo=all(p.cumplido for p in puntos), fecha_aceptacion=proyecto.fecha_aceptacion_cierre,
        aceptado_por_nombre=proyecto.aceptado_por_nombre, comentario=proyecto.comentario_cierre,
    )


async def aceptar_cierre(db: AsyncSession, actor: Actor, id_proyecto: int, data: AceptacionCierreIn) -> CierreRead:
    proyecto = await _proyecto(db, actor, id_proyecto)
    es_po = actor.id_usuario is not None and proyecto.product_owner_id == actor.id_usuario
    exigir(es_po or (proyecto.product_owner_id is None and actor.gestiona_proyecto(proyecto)) or actor.alcance_total,
           "Solo el Product Owner (o quien gestiona el proyecto, si el Product Owner es externo) acepta el cierre")
    if proyecto.fecha_aceptacion_cierre is not None:
        raise BusinessRuleError("El cierre ya fue aceptado")
    pendientes = [p.etiqueta for p in await _puntos(db, proyecto) if not p.cumplido]
    if pendientes:
        raise BusinessRuleError("Faltan puntos del cierre: " + "; ".join(pendientes))
    externo = proyecto.product_owner_nombre if proyecto.product_owner_id is None and proyecto.product_owner_nombre else None
    proyecto.fecha_aceptacion_cierre = calendario.hoy()
    proyecto.aceptado_por_nombre = f"{actor.nombre} (por {externo})" if externo and not es_po else actor.nombre
    proyecto.comentario_cierre = data.comentario
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion", resumen="Aceptó el cierre del proyecto")
    await db.commit()
    return await cierre(db, actor, id_proyecto)


# ---------- Lecciones ----------
async def lecciones(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[LeccionRead]:
    proyecto = await _proyecto(db, actor, id_proyecto)
    ids = await finanzas_service.alcance(db, proyecto)
    filas = await db.scalars(select(LeccionAprendida).where(LeccionAprendida.id_proyecto.in_(ids)).order_by(LeccionAprendida.fecha.desc()))
    return [LeccionRead.model_validate(x) for x in filas]


async def registrar_leccion(db: AsyncSession, actor: Actor, id_proyecto: int, data: LeccionIn) -> LeccionRead:
    await _proyecto(db, actor, id_proyecto)
    leccion = LeccionAprendida(id_proyecto=id_proyecto, tipo=data.tipo.value, categoria=data.categoria.value,
                               descripcion=data.descripcion, recomendacion=data.recomendacion, autor_nombre=actor.nombre)
    db.add(leccion)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Registró una lección aprendida ({data.tipo.value}, {data.categoria.value})")
    await db.commit()
    await db.refresh(leccion)
    return LeccionRead.model_validate(leccion)


async def eliminar_leccion(db: AsyncSession, actor: Actor, id_proyecto: int, id_leccion: int) -> None:
    proyecto = await _proyecto(db, actor, id_proyecto)
    exigir(actor.gestiona_proyecto(proyecto), f"{MSG_GESTION} eliminan lecciones")
    leccion = await db.get(LeccionAprendida, id_leccion)
    if leccion is None or leccion.id_proyecto != id_proyecto:
        raise NotFoundError(f"La lección {id_leccion} no existe en el proyecto {id_proyecto}")
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="baja",
                                resumen=f"Eliminó una lección aprendida ({leccion.tipo})", cambios={"descripcion": [leccion.descripcion, None]})
    await db.delete(leccion)
    await db.commit()
