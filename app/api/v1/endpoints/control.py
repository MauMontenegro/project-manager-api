"""Control PMO de un proyecto: finanzas, pronóstico, líneas base, cambios, riesgos, estatus, valor y cierre."""
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentActor
from app.schemas.control import (
    AceptacionCierreIn, BeneficioIn, Beneficios, BusinessCaseIn, BusinessCaseRead, CambioIn, CambioRead, CambioUpdate,
    CierreRead, DecisionCambioIn, FlujoCaja, GastoIn, GastoRead, GastoUpdate, LeccionIn, LeccionRead, LineaBaseIn,
    LineaBaseRead, LineasBase, MaterializarIn, PresupuestoIn, PresupuestoRead, PronosticoRead, ReporteEstatusIn,
    ReporteEstatusRead, RiesgoIn, RiesgoRead, RiesgoUpdate, ValorGanado,
)
from app.schemas.proyecto import CambioFechaRead
from app.services import control_service, finanzas_service, historial_fechas_service, riesgo_service, seguimiento_service

router = APIRouter(prefix="/proyectos/{id_proyecto}", tags=["Control PMO"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
SIN_CONTENIDO = {"status_code": status.HTTP_204_NO_CONTENT}


# ---------- Finanzas ----------
@router.get("/presupuesto", response_model=PresupuestoRead)
async def obtener_presupuesto(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """Presupuesto en dinero por partida contra lo planeado y lo ejercido. Solo Gerente y Administrador."""
    return await finanzas_service.presupuesto(db, actor, id_proyecto)


@router.put("/presupuesto", response_model=PresupuestoRead)
async def fijar_presupuesto(id_proyecto: int, data: PresupuestoIn, db: DbSession, actor: CurrentActor):
    """Solo en el proyecto de primer nivel (normal o conjunto). Recalcula el semáforo de costo."""
    return await finanzas_service.fijar_presupuesto(db, actor, id_proyecto, data)


@router.get("/gastos", response_model=list[GastoRead])
async def listar_gastos(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await finanzas_service.listar_gastos(db, actor, id_proyecto)


@router.post("/gastos", response_model=GastoRead, status_code=status.HTTP_201_CREATED)
async def crear_gasto(id_proyecto: int, data: GastoIn, db: DbSession, actor: CurrentActor):
    return await finanzas_service.crear_gasto(db, actor, id_proyecto, data)


@router.patch("/gastos/{id_gasto}", response_model=GastoRead)
async def actualizar_gasto(id_proyecto: int, id_gasto: int, data: GastoUpdate, db: DbSession, actor: CurrentActor):
    return await finanzas_service.actualizar_gasto(db, actor, id_proyecto, id_gasto, data)


@router.delete("/gastos/{id_gasto}", **SIN_CONTENIDO)
async def eliminar_gasto(id_proyecto: int, id_gasto: int, db: DbSession, actor: CurrentActor):
    await finanzas_service.eliminar_gasto(db, actor, id_proyecto, id_gasto)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/valor-ganado", response_model=ValorGanado)
async def valor_ganado(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """BAC, PV, EV, AC, CPI, SPI, EAC… y la curva S semanal. Sin permiso de costos, en % del presupuesto."""
    return await finanzas_service.valor_ganado(db, actor, id_proyecto)


@router.get("/flujo-caja", response_model=FlujoCaja)
async def flujo_caja(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """Planeado vs. real por mes (mano de obra, proveedores y gastos). Solo Gerente y Administrador."""
    return await finanzas_service.flujo_caja(db, actor, id_proyecto)


# ---------- Plan ----------
@router.get("/pronostico", response_model=PronosticoRead)
async def pronostico(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """Fecha proyectada por ruta crítica, ruta crítica y fin proyectado de cada tarea abierta."""
    return await control_service.pronostico(db, actor, id_proyecto)


@router.get("/lineas-base", response_model=LineasBase)
async def lineas_base(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await control_service.lineas_base(db, actor, id_proyecto)


@router.post("/lineas-base", response_model=LineaBaseRead, status_code=status.HTTP_201_CREATED)
async def fijar_linea_base(id_proyecto: int, data: LineaBaseIn, db: DbSession, actor: CurrentActor):
    return await control_service.fijar_linea_base(db, actor, id_proyecto, data)


@router.get("/historial-fechas", response_model=list[CambioFechaRead])
async def historial_fechas(id_proyecto: int, db: DbSession, actor: CurrentActor):
    """Cambios de la fecha tentativa y la comprometida con su motivo, más reciente primero (en un conjunto, también los
    de sus subproyectos)."""
    return await historial_fechas_service.listar(db, actor, id_proyecto)


@router.get("/cambios", response_model=list[CambioRead])
async def listar_cambios(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await control_service.listar_cambios(db, actor, id_proyecto)


@router.post("/cambios", response_model=CambioRead, status_code=status.HTTP_201_CREATED)
async def crear_cambio(id_proyecto: int, data: CambioIn, db: DbSession, actor: CurrentActor):
    return await control_service.crear_cambio(db, actor, id_proyecto, data)


@router.patch("/cambios/{id_cambio}", response_model=CambioRead)
async def actualizar_cambio(id_proyecto: int, id_cambio: int, data: CambioUpdate, db: DbSession, actor: CurrentActor):
    return await control_service.actualizar_cambio(db, actor, id_proyecto, id_cambio, data)


@router.delete("/cambios/{id_cambio}", **SIN_CONTENIDO)
async def eliminar_cambio(id_proyecto: int, id_cambio: int, db: DbSession, actor: CurrentActor):
    await control_service.eliminar_cambio(db, actor, id_proyecto, id_cambio)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/cambios/{id_cambio}/decision", response_model=CambioRead)
async def decidir_cambio(id_proyecto: int, id_cambio: int, data: DecisionCambioIn, db: DbSession, actor: CurrentActor):
    """Product Owner (o quien gestiona, si es externo). Aprobado: aplica el impacto y fija una nueva línea base."""
    return await control_service.decidir_cambio(db, actor, id_proyecto, id_cambio, data)


# ---------- Riesgos ----------
@router.get("/riesgos", response_model=list[RiesgoRead])
async def listar_riesgos(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await riesgo_service.listar(db, actor, id_proyecto)


@router.post("/riesgos", response_model=RiesgoRead, status_code=status.HTTP_201_CREATED)
async def crear_riesgo(id_proyecto: int, data: RiesgoIn, db: DbSession, actor: CurrentActor):
    return await riesgo_service.crear(db, actor, id_proyecto, data)


@router.patch("/riesgos/{id_riesgo}", response_model=RiesgoRead)
async def actualizar_riesgo(id_proyecto: int, id_riesgo: int, data: RiesgoUpdate, db: DbSession, actor: CurrentActor):
    return await riesgo_service.actualizar(db, actor, id_proyecto, id_riesgo, data)


@router.delete("/riesgos/{id_riesgo}", **SIN_CONTENIDO)
async def eliminar_riesgo(id_proyecto: int, id_riesgo: int, db: DbSession, actor: CurrentActor):
    await riesgo_service.eliminar(db, actor, id_proyecto, id_riesgo)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/riesgos/{id_riesgo}/materializar", response_model=RiesgoRead)
async def materializar_riesgo(id_proyecto: int, id_riesgo: int, data: MaterializarIn, db: DbSession, actor: CurrentActor):
    """Registra el bloqueo correspondiente y deja el riesgo como materializado."""
    return await riesgo_service.materializar(db, actor, id_proyecto, id_riesgo, data)


# ---------- Estatus ----------
@router.get("/estatus", response_model=list[ReporteEstatusRead])
async def listar_estatus(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.listar_estatus(db, actor, id_proyecto)


@router.put("/estatus", response_model=ReporteEstatusRead)
async def guardar_estatus(id_proyecto: int, data: ReporteEstatusIn, db: DbSession, actor: CurrentActor):
    """Uno por semana: si ya existe el de esa semana, se reemplaza."""
    return await seguimiento_service.guardar_estatus(db, actor, id_proyecto, data)


# ---------- Valor y cierre ----------
@router.get("/business-case", response_model=BusinessCaseRead)
async def business_case(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.business_case(db, actor, id_proyecto)


@router.put("/business-case", response_model=BusinessCaseRead)
async def guardar_business_case(id_proyecto: int, data: BusinessCaseIn, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.guardar_business_case(db, actor, id_proyecto, data)


@router.get("/beneficios", response_model=Beneficios)
async def beneficios(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.beneficios(db, actor, id_proyecto)


@router.post("/beneficios", response_model=Beneficios, status_code=status.HTTP_201_CREATED)
async def registrar_beneficio(id_proyecto: int, data: BeneficioIn, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.registrar_beneficio(db, actor, id_proyecto, data)


@router.delete("/beneficios/{id_beneficio}", **SIN_CONTENIDO)
async def eliminar_beneficio(id_proyecto: int, id_beneficio: int, db: DbSession, actor: CurrentActor):
    await seguimiento_service.eliminar_beneficio(db, actor, id_proyecto, id_beneficio)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/cierre", response_model=CierreRead)
async def cierre(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.cierre(db, actor, id_proyecto)


@router.post("/cierre/aceptacion", response_model=CierreRead)
async def aceptar_cierre(id_proyecto: int, data: AceptacionCierreIn, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.aceptar_cierre(db, actor, id_proyecto, data)


@router.get("/lecciones", response_model=list[LeccionRead])
async def lecciones(id_proyecto: int, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.lecciones(db, actor, id_proyecto)


@router.post("/lecciones", response_model=LeccionRead, status_code=status.HTTP_201_CREATED)
async def registrar_leccion(id_proyecto: int, data: LeccionIn, db: DbSession, actor: CurrentActor):
    return await seguimiento_service.registrar_leccion(db, actor, id_proyecto, data)


@router.delete("/lecciones/{id_leccion}", **SIN_CONTENIDO)
async def eliminar_leccion(id_proyecto: int, id_leccion: int, db: DbSession, actor: CurrentActor):
    await seguimiento_service.eliminar_leccion(db, actor, id_proyecto, id_leccion)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
