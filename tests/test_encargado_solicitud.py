"""Aprobar una solicitud asigna un encargado sin crear el proyecto; el encargado (o un evaluador) lo arma después."""
from sqlalchemy import select

from app.models.demanda import AvisoSolicitud, SolicitudDemanda
from tests.db import con_db, nueva_solicitud, nuevo_usuario


@con_db
async def test_guarda_aprobada_con_encargado_y_aviso_asignada(db):
    solicitante, encargado = await nuevo_usuario(db), await nuevo_usuario(db)
    s = await nueva_solicitud(db, solicitante, estado="Aprobada")
    s.id_encargado = encargado.id_usuario
    db.add(AvisoSolicitud(id_solicitud=s.id_solicitud, id_usuario=encargado.id_usuario, tipo="Asignada"))
    await db.flush()
    leida = await db.get(SolicitudDemanda, s.id_solicitud, populate_existing=True)
    assert (leida.estado_demanda, leida.id_encargado) == ("Aprobada", encargado.id_usuario)
    tipos = await db.scalars(select(AvisoSolicitud.tipo).where(AvisoSolicitud.id_solicitud == s.id_solicitud))
    assert list(tipos) == ["Asignada"]
