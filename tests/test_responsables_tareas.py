"""Cualquier persona activa puede ser responsable de una tarea: sin asignarla antes al proyecto."""
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.exceptions import BusinessRuleError
from app.models.operacion import EtapaProyecto
from app.schemas.tarea import TareaCreate
from app.services import calendario, colaboracion_service, tarea_service
from tests.db import con_db, nuevo_usuario, proyecto_con_fechas

HOY = calendario.hoy()


def _tarea(id_usuario, id_etapa=None) -> TareaCreate:
    return TareaCreate(titulo="Tarea", id_etapa=id_etapa, id_usuario=id_usuario, horas_asignadas=Decimal(0),
                       fecha_inicio=HOY, fecha_fin=HOY + timedelta(days=2))


async def _etapa(db, id_proyecto):
    return await db.scalar(select(EtapaProyecto.id_etapa).where(EtapaProyecto.id_proyecto == id_proyecto).limit(1))


@con_db
async def test_persona_sin_asignacion_es_responsable(db):
    p, gerente = await proyecto_con_fechas(db)
    persona = await nuevo_usuario(db)
    t = await tarea_service.crear_tarea(db, gerente, p.id_proyecto, _tarea(persona.id_usuario, await _etapa(db, p.id_proyecto)))
    assert t.id_usuario == persona.id_usuario


@con_db
async def test_tarea_general_del_conjunto_con_cualquier_persona(db):
    p, gerente = await proyecto_con_fechas(db, conjunto=True)
    persona = await nuevo_usuario(db)
    t = await tarea_service.crear_tarea(db, gerente, p.id_proyecto, _tarea(persona.id_usuario))
    assert t.id_usuario == persona.id_usuario


@con_db
async def test_persona_inactiva_no_es_responsable(db):
    p, gerente = await proyecto_con_fechas(db)
    inactiva = await nuevo_usuario(db, activo=False)
    with pytest.raises(BusinessRuleError):
        await tarea_service.crear_tarea(db, gerente, p.id_proyecto, _tarea(inactiva.id_usuario, await _etapa(db, p.id_proyecto)))


@con_db
async def test_responsable_aparece_entre_involucrados(db):
    p, gerente = await proyecto_con_fechas(db)
    persona = await nuevo_usuario(db)
    await tarea_service.crear_tarea(db, gerente, p.id_proyecto, _tarea(persona.id_usuario, await _etapa(db, p.id_proyecto)))
    assert persona.id_usuario in [i.id_usuario for i in await colaboracion_service.involucrados(db, p.id_proyecto)]
