"""Las fechas del proyecto no limitan tareas; historial de fechas con motivo; desfase contra la comprometida."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.core.exceptions import BusinessRuleError
from app.models.control import CambioFechaProyecto
from sqlalchemy import select

from app.models.operacion import EtapaProyecto, Tarea
from app.models.tablas_uniones import AsignacionRecurso
from app.schemas.control import CambioIn, DecisionCambioIn
from app.schemas.proyecto import ProyectoUpdate
from app.schemas.tarea import TareaCreate
from app.services import (
    calendario, configuracion_service, control_service, desfase_service, historial_fechas_service, proyecto_service, tarea_service,
)
from tests.db import con_db, proyecto_con_fechas

HOY = calendario.hoy()


@con_db
async def test_tarea_puede_pasar_del_fin_del_proyecto(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    etapa = await db.scalar(select(EtapaProyecto.id_etapa).where(EtapaProyecto.id_proyecto == p.id_proyecto).limit(1))
    db.add(AsignacionRecurso(id_proyecto=p.id_proyecto, id_usuario=p.lider_id, perfil_requerido="Líder"))
    await db.flush()
    t = await tarea_service.crear_tarea(db, gerente, p.id_proyecto, TareaCreate(
        titulo="Después del fin", id_etapa=etapa, id_usuario=p.lider_id, horas_asignadas=Decimal(0),
        fecha_inicio=HOY + timedelta(days=35), fecha_fin=HOY + timedelta(days=40)))
    assert t.fecha_fin == HOY + timedelta(days=40)


@con_db
async def test_acortar_fechas_con_tareas_despues(db):
    p, _ = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    db.add(Tarea(id_proyecto=p.id_proyecto, id_usuario=p.lider_id, titulo="Tarde", horas_asignadas=Decimal(0),
                 fecha_inicio=HOY + timedelta(days=25), fecha_fin=HOY + timedelta(days=28)))
    await db.flush()
    p.fecha_comprometida = p.fecha_tentativa = HOY + timedelta(days=5)
    await tarea_service.validar_proyecto_contra_tareas(db, p)


@con_db
async def test_fin_antes_del_registro_sigue_fallando(db):
    p, _ = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    p.fecha_comprometida = p.fecha_registro - timedelta(days=1)
    with pytest.raises(BusinessRuleError):
        await tarea_service.validar_proyecto_contra_tareas(db, p)


# ---------- Historial de fechas ----------
async def _filas(db, id_proyecto):
    return list(await db.scalars(
        select(CambioFechaProyecto).where(CambioFechaProyecto.id_proyecto == id_proyecto)
        .order_by(CambioFechaProyecto.id_cambio_fecha).execution_options(populate_existing=True)
    ))


@con_db
async def test_crear_registra_fechas_iniciales(db):
    p, _ = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    filas = await _filas(db, p.id_proyecto)
    assert {(f.campo, f.fecha_anterior, f.fecha_nueva) for f in filas} == {
        ("fecha_tentativa", None, HOY + timedelta(days=20)), ("fecha_comprometida", None, HOY + timedelta(days=30))}


@con_db
async def test_editar_solo_nombre_no_registra(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    await proyecto_service.actualizar_proyecto(db, gerente, p.id_proyecto, ProyectoUpdate(nombre_proyecto="Otro nombre"))
    assert len(await _filas(db, p.id_proyecto)) == 2


@con_db
async def test_mover_comprometida_exige_motivo(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    nueva = HOY + timedelta(days=40)
    with pytest.raises(BusinessRuleError, match="Indica el motivo del cambio de la fecha comprometida"):
        await proyecto_service.actualizar_proyecto(db, gerente, p.id_proyecto, ProyectoUpdate(fecha_comprometida=nueva))
    await proyecto_service.actualizar_proyecto(db, gerente, p.id_proyecto,
                                               ProyectoUpdate(fecha_comprometida=nueva, motivo_fechas="Retraso del proveedor"))
    ultima = (await _filas(db, p.id_proyecto))[-1]
    assert (ultima.campo, ultima.fecha_anterior, ultima.fecha_nueva, ultima.motivo) == (
        "fecha_comprometida", HOY + timedelta(days=30), nueva, "Retraso del proveedor")
    assert ultima.actor_nombre == gerente.nombre


@con_db
async def test_primera_comprometida_sin_motivo_se_acepta(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20))
    await proyecto_service.actualizar_proyecto(db, gerente, p.id_proyecto, ProyectoUpdate(fecha_comprometida=HOY + timedelta(days=30)))
    ultima = (await _filas(db, p.id_proyecto))[-1]
    assert (ultima.campo, ultima.fecha_anterior, ultima.motivo) == ("fecha_comprometida", None, None)


@con_db
async def test_tentativa_sin_motivo_se_acepta(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    await proyecto_service.actualizar_proyecto(db, gerente, p.id_proyecto, ProyectoUpdate(fecha_tentativa=HOY + timedelta(days=25)))
    ultima = (await _filas(db, p.id_proyecto))[-1]
    assert (ultima.campo, ultima.fecha_anterior, ultima.fecha_nueva) == ("fecha_tentativa", HOY + timedelta(days=20), HOY + timedelta(days=25))


@con_db
async def test_cambio_aprobado_registra_con_su_solicitud(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30))
    cambio = await control_service.crear_cambio(db, gerente, p.id_proyecto, CambioIn(
        titulo="Más alcance", descripcion="Se agrega el módulo de incapacidades", tipo="Plazo", impacto_dias=3))
    await control_service.decidir_cambio(db, gerente, p.id_proyecto, cambio.id_cambio, DecisionCambioIn(aprobar=True))
    filas = [f for f in await _filas(db, p.id_proyecto) if f.id_solicitud_cambio == cambio.id_cambio]
    assert [(f.campo, f.fecha_anterior, f.motivo) for f in filas if f.campo == "fecha_comprometida"] == [
        ("fecha_comprometida", HOY + timedelta(days=30), "Se agrega el módulo de incapacidades")]


@con_db
async def test_historial_de_conjunto_incluye_subproyectos(db):
    p, gerente = await proyecto_con_fechas(db, HOY + timedelta(days=20), HOY + timedelta(days=30), conjunto=True)
    historial = await historial_fechas_service.listar(db, gerente, p.id_proyecto)
    ids = {h.id_proyecto for h in historial}
    assert {h.id_proyecto for h in p.subproyectos} <= ids
    assert all(h.nombre_proyecto for h in historial)


# ---------- Desfase contra la comprometida ----------
async def _con_tarea_tarde(db, comprometida, dias_tarde):
    p, _ = await proyecto_con_fechas(db, comprometida, comprometida)
    config = await configuracion_service.obtener(db)
    fin = control_service.sumar_habiles(config, comprometida, dias_tarde)
    db.add(Tarea(id_proyecto=p.id_proyecto, id_usuario=p.lider_id, titulo="Tarde", horas_asignadas=Decimal(0),
                 fecha_inicio=comprometida, fecha_fin=fin))
    await db.flush()
    await desfase_service.aplicar(db, [p])
    return p


@con_db
async def test_desfase_comprometido(db):
    comprometida = control_service.sumar_habiles(await configuracion_service.obtener(db), HOY, 1)
    p = await _con_tarea_tarde(db, comprometida, 5)
    assert p.desfase_comprometido_dias == 5


@con_db
async def test_sin_comprometida_es_nulo(db):
    p, _ = await proyecto_con_fechas(db, HOY + timedelta(days=20))
    await desfase_service.aplicar(db, [p])
    assert p.desfase_comprometido_dias is None
