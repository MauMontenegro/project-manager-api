"""Estatus del proyecto: Sin atender → En curso → … → Finalizado (también en sus etapas)."""
from sqlalchemy import select

from app.models.operacion import EtapaProyecto
from app.services import proyecto_service
from tests.db import con_db, proyecto_con_fechas


@con_db
async def test_nace_sin_atender(db):
    p, _ = await proyecto_con_fechas(db)
    assert p.estado_proyecto == "Sin atender"


@con_db
async def test_iniciar_lo_pone_en_curso(db):
    p, gerente = await proyecto_con_fechas(db)
    r = await proyecto_service.iniciar_proyecto(db, gerente, p.id_proyecto)
    assert r.estado_proyecto == "En curso"
    estados = set(await db.scalars(select(EtapaProyecto.estado_etapa).where(EtapaProyecto.id_proyecto == p.id_proyecto)
                                  .execution_options(populate_existing=True)))
    assert estados <= {"Sin atender", "En curso"}


@con_db
async def test_la_ultima_etapa_permite_finalizado(db):
    p, _ = await proyecto_con_fechas(db)
    ultima = await db.scalar(select(EtapaProyecto).where(EtapaProyecto.id_proyecto == p.id_proyecto)
                             .order_by(EtapaProyecto.orden_secuencia.desc()).limit(1))
    assert "Finalizado" in ultima.estados_permitidos
