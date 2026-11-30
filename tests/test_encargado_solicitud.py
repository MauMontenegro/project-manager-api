"""Aprobar una solicitud asigna un encargado sin crear el proyecto; el encargado (o un evaluador) lo arma después."""
import pytest
from sqlalchemy import select

from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.models.demanda import AvisoSolicitud, SolicitudDemanda
from app.models.enums import RolSistema, TipoRecurso
from app.models.proyecto import Proyecto
from app.schemas.control import AprobarSolicitudIn, SolicitudUpdate
from app.schemas.ia import DefinicionProyecto
from app.schemas.proyecto import ProyectoCreate
from app.services import demanda_service, ia_service, proyecto_service
from tests.db import actor_de, con_db, nueva_solicitud, nuevo_usuario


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


# ---------- Aprobar con encargado ----------


async def _avisos(db, id_solicitud) -> dict[tuple[int, str], bool]:
    """(id_usuario, tipo) → leída."""
    filas = await db.execute(
        select(AvisoSolicitud.id_usuario, AvisoSolicitud.tipo, AvisoSolicitud.leida)
        .where(AvisoSolicitud.id_solicitud == id_solicitud).execution_options(populate_existing=True)
    )
    return {(u, t): leida for u, t, leida in filas}


async def _escenario(db, estado="En Análisis", departamentos=None):
    gerente = await nuevo_usuario(db, RolSistema.GERENTE)
    solicitante, encargado = await nuevo_usuario(db), await nuevo_usuario(db)
    s = await nueva_solicitud(db, solicitante, estado=estado, departamentos=departamentos)
    return gerente, solicitante, encargado, s


@con_db
async def test_aprobar_no_crea_proyecto(db):
    gerente, solicitante, encargado, s = await _escenario(db)
    db.add(AvisoSolicitud(id_solicitud=s.id_solicitud, id_usuario=gerente.id_usuario, tipo="Evaluar"))
    await db.flush()
    r = await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))
    assert (r.estado_demanda, r.id_encargado, r.id_proyecto) == ("Aprobada", encargado.id_usuario, None)
    assert await db.scalar(select(Proyecto.id_proyecto).where(Proyecto.id_solicitud == s.id_solicitud)) is None
    avisos = await _avisos(db, s.id_solicitud)
    assert avisos[(gerente.id_usuario, "Evaluar")] is True
    assert avisos[(solicitante.id_usuario, "Aprobada")] is False
    assert avisos[(encargado.id_usuario, "Asignada")] is False


@con_db
async def test_aprobar_exige_departamentos(db):
    gerente, _, encargado, s = await _escenario(db, departamentos=[])
    with pytest.raises(BusinessRuleError):
        await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))


@con_db
async def test_aprobar_solo_evaluadores(db):
    _, _, encargado, s = await _escenario(db)
    otro = await nuevo_usuario(db)
    with pytest.raises((ForbiddenError, NotFoundError)):
        await demanda_service.aprobar(db, actor_de(otro), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))


@con_db
async def test_encargado_inactivo_o_activo_fisico_rechazado(db):
    gerente, _, _, s = await _escenario(db)
    for invalido in (await nuevo_usuario(db, activo=False), await nuevo_usuario(db, tipo_recurso=TipoRecurso.ACTIVO)):
        with pytest.raises(BusinessRuleError):
            await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=invalido.id_usuario))


@con_db
async def test_cambiar_encargado(db):
    gerente, solicitante, encargado, s = await _escenario(db)
    nuevo = await nuevo_usuario(db)
    await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))
    r = await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=nuevo.id_usuario))
    assert (r.estado_demanda, r.id_encargado) == ("Aprobada", nuevo.id_usuario)
    avisos = await _avisos(db, s.id_solicitud)
    assert avisos[(encargado.id_usuario, "Asignada")] is True
    assert avisos[(nuevo.id_usuario, "Asignada")] is False
    assert [k for k in avisos if k[0] == solicitante.id_usuario] == [(solicitante.id_usuario, "Aprobada")]
    # El mismo otra vez no choca con el aviso único.
    await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=nuevo.id_usuario))


@con_db
async def test_aprobar_resuelta_falla(db):
    gerente = await nuevo_usuario(db, RolSistema.GERENTE)
    for estado in ("En Ejecución", "Rechazado", "Retirada"):
        s = await nueva_solicitud(db, gerente, estado=estado)
        with pytest.raises(BusinessRuleError):
            await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=gerente.id_usuario))
    borrador = await nueva_solicitud(db, await nuevo_usuario(db), estado="Borrador")
    with pytest.raises((BusinessRuleError, NotFoundError)):
        await demanda_service.aprobar(db, actor_de(gerente), borrador.id_solicitud, AprobarSolicitudIn(id_encargado=gerente.id_usuario))


@con_db
async def test_encargado_ve_la_solicitud(db):
    gerente, _, encargado, s = await _escenario(db)
    await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))
    assert (await demanda_service.obtener(db, actor_de(encargado), s.id_solicitud)).id_solicitud == s.id_solicitud
    assert s.id_solicitud in [x.id_solicitud for x in await demanda_service.listar(db, actor_de(encargado))]
    with pytest.raises(NotFoundError):
        await demanda_service.obtener(db, actor_de(await nuevo_usuario(db)), s.id_solicitud)


@con_db
async def test_rechazar_por_armar_cierra_aviso_encargado(db):
    gerente, _, encargado, s = await _escenario(db)
    await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))
    r = await demanda_service.actualizar(db, actor_de(gerente), s.id_solicitud,
                                         SolicitudUpdate(estado_demanda="Rechazado", notas_analisis="Ya no procede"))
    assert r.estado_demanda == "Rechazado"
    assert (await _avisos(db, s.id_solicitud))[(encargado.id_usuario, "Asignada")] is True


@con_db
async def test_dias_espera_solo_en_evaluacion(db):
    gerente, _, encargado, s = await _escenario(db)
    r = await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))
    assert r.dias_espera is None


# ---------- Armar el proyecto ----------
async def _aprobada(db, departamentos=None):
    gerente, solicitante, encargado, s = await _escenario(db, departamentos=departamentos)
    await demanda_service.aprobar(db, actor_de(gerente), s.id_solicitud, AprobarSolicitudIn(id_encargado=encargado.id_usuario))
    return gerente, encargado, s


def _alta(s, lider_id, **extra) -> ProyectoCreate:
    datos = {"nombre_proyecto": s.titulo, "objetivo": "Objetivo de prueba", "lider_id": lider_id, "id_solicitud": s.id_solicitud,
             "departamento": "Desarrollo de Software"}
    return ProyectoCreate(**(datos | extra))


async def _estado(db, s):
    return await db.scalar(select(SolicitudDemanda.estado_demanda).where(SolicitudDemanda.id_solicitud == s.id_solicitud)
                           .execution_options(populate_existing=True))


@con_db
async def test_encargado_usuario_arma_el_proyecto(db):
    _, encargado, s = await _aprobada(db)
    p = await proyecto_service.crear_proyecto(db, actor_de(encargado), _alta(s, encargado.id_usuario))
    assert p.lider_id == encargado.id_usuario
    assert await _estado(db, s) == "En Ejecución"
    assert (await _avisos(db, s.id_solicitud))[(encargado.id_usuario, "Asignada")] is True


@con_db
async def test_gerente_arma_con_lider_encargado(db):
    gerente, encargado, s = await _aprobada(db)
    p = await proyecto_service.crear_proyecto(db, actor_de(gerente), _alta(s, encargado.id_usuario))
    assert p.lider_id == encargado.id_usuario


@con_db
async def test_lider_distinto_al_encargado_falla(db):
    gerente, _, s = await _aprobada(db)
    with pytest.raises(BusinessRuleError, match="El líder es el encargado de la solicitud"):
        await proyecto_service.crear_proyecto(db, actor_de(gerente), _alta(s, gerente.id_usuario))


@con_db
async def test_otro_usuario_no_arma(db):
    _, encargado, s = await _aprobada(db)
    with pytest.raises(ForbiddenError):
        await proyecto_service.crear_proyecto(db, actor_de(await nuevo_usuario(db)), _alta(s, encargado.id_usuario))


@con_db
async def test_armar_exige_aprobada(db):
    gerente, _, encargado, s = await _escenario(db)
    with pytest.raises(BusinessRuleError, match="Apruébala"):
        await proyecto_service.crear_proyecto(db, actor_de(gerente), _alta(s, encargado.id_usuario))


@con_db
async def test_conjunto_armado_por_encargado(db):
    _, encargado, s = await _aprobada(db, departamentos=["Desarrollo de Software", "Procesos"])
    lider_procesos = await nuevo_usuario(db)
    alta = _alta(s, encargado.id_usuario, departamento=None, es_conjunto=True, subproyectos=[
        {"departamento": "Desarrollo de Software", "lider_id": encargado.id_usuario},
        {"departamento": "Procesos", "lider_id": lider_procesos.id_usuario},
    ])
    p = await proyecto_service.crear_proyecto(db, actor_de(encargado), alta)
    assert p.es_conjunto and p.lider_id == encargado.id_usuario
    assert sorted(h.lider_id for h in p.subproyectos) == sorted([encargado.id_usuario, lider_procesos.id_usuario])


@con_db
async def test_borrar_proyecto_regresa_a_por_armar(db):
    _, encargado, s = await _aprobada(db)
    p = await proyecto_service.crear_proyecto(db, actor_de(encargado), _alta(s, encargado.id_usuario))
    admin = await nuevo_usuario(db, RolSistema.ADMINISTRADOR)
    await proyecto_service.eliminar_proyecto(db, actor_de(admin), p.id_proyecto)
    assert await _estado(db, s) == "Aprobada"
    assert await db.scalar(select(SolicitudDemanda.id_encargado).where(SolicitudDemanda.id_solicitud == s.id_solicitud)) == encargado.id_usuario


@con_db
async def test_definir_con_ia_mismo_permiso_que_armar(db):
    _, encargado, s = await _aprobada(db)
    # Quien no la ve recibe 404, como en el resto de la API.
    with pytest.raises((ForbiddenError, NotFoundError)):
        await ia_service.definir_proyecto(db, actor_de(await nuevo_usuario(db)), s.id_solicitud)
    original = ia_service._generar

    async def falso(*_a, **_k):
        return DefinicionProyecto(objetivo="o", alcance="a", fuera_de_alcance="f")

    ia_service._generar = falso
    try:
        r = await ia_service.definir_proyecto(db, actor_de(encargado), s.id_solicitud)
    finally:
        ia_service._generar = original
    assert r.objetivo == "o"


@con_db
async def test_armar_respeta_los_departamentos_aprobados(db):
    _, encargado, s = await _aprobada(db)  # aprobada solo para Desarrollo de Software
    with pytest.raises(BusinessRuleError, match="departamentos aprobados"):
        await proyecto_service.crear_proyecto(db, actor_de(encargado), _alta(s, encargado.id_usuario, departamento="Infraestructura"))
    otro = await nuevo_usuario(db)
    conjunto = _alta(s, encargado.id_usuario, departamento=None, es_conjunto=True, subproyectos=[
        {"departamento": "Desarrollo de Software", "lider_id": encargado.id_usuario},
        {"departamento": "Procesos", "lider_id": otro.id_usuario},
    ])
    with pytest.raises(BusinessRuleError, match="departamentos aprobados"):
        await proyecto_service.crear_proyecto(db, actor_de(encargado), conjunto)
