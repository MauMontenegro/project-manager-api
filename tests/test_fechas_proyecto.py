"""Las fechas del proyecto no limitan tareas; historial de fechas con motivo; desfase contra la comprometida."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.core.exceptions import BusinessRuleError
from sqlalchemy import select

from app.models.operacion import EtapaProyecto, Tarea
from app.models.tablas_uniones import AsignacionRecurso
from app.schemas.tarea import TareaCreate
from app.services import calendario, tarea_service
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
