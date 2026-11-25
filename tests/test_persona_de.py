"""Primer acceso y accesos siguientes con Auth0: cuándo se liga, cuándo no y qué se responde."""
import asyncio

import httpx
import pytest

from app.core.exceptions import ForbiddenError, ServiceUnavailableError
from app.models.enums import TipoRecurso
from app.models.equipo import Bitacora
from app.models.organizacion import Usuario
from app.services import auth0_service


class DbFalsa:
    def __init__(self):
        self.agregados: list = []
        self.commits = 0

    def add(self, obj):
        self.agregados.append(obj)

    async def commit(self):
        self.commits += 1


def _persona(id_usuario=1, **cambios) -> Usuario:
    datos = {"id_usuario": id_usuario, "nombre": f"Persona {id_usuario}", "activo": True,
             "tipo_recurso": TipoRecurso.INTERNO.value, "id_auth0": None, **cambios}
    return Usuario(**datos)


@pytest.fixture
def escenario(monkeypatch):
    """Arma lo que devuelve la base y /userinfo para cada prueba."""
    estado = {"ligada": None, "candidatos": [], "userinfo": {"email": "ana@petroil.com.mx", "email_verified": True}}

    async def por_cuenta(_db, _sub):
        return estado["ligada"]

    async def candidatos(_db, _ident):
        return estado["candidatos"]

    async def userinfo(_token):
        return estado["userinfo"]

    monkeypatch.setattr(auth0_service, "_por_cuenta", por_cuenta)
    monkeypatch.setattr(auth0_service, "_candidatos", candidatos)
    monkeypatch.setattr(auth0_service, "_userinfo", userinfo)
    return estado


def _entrar(db, sub="auth0|nuevo"):
    return asyncio.run(auth0_service.persona_de(db, sub, "token"))


def test_cuenta_ya_ligada_entra_sin_consultar_userinfo(escenario, monkeypatch):
    escenario["ligada"] = _persona(id_auth0="auth0|nuevo")

    async def no_llamar(_token):
        raise AssertionError("no debe consultar /userinfo")

    monkeypatch.setattr(auth0_service, "_userinfo", no_llamar)
    db = DbFalsa()
    assert _entrar(db).id_usuario == 1
    assert db.commits == 0


def test_cuenta_ligada_e_inactiva_no_entra(escenario):
    escenario["ligada"] = _persona(id_auth0="auth0|nuevo", activo=False)
    with pytest.raises(ForbiddenError, match="inactiva"):
        _entrar(DbFalsa())


def test_primer_acceso_liga_y_registra_en_bitacora(escenario):
    ana = _persona()
    escenario["candidatos"] = [ana]
    db = DbFalsa()
    assert _entrar(db) is ana
    assert ana.id_auth0 == "auth0|nuevo"
    assert db.commits == 1
    assert [b.accion for b in db.agregados if isinstance(b, Bitacora)] == ["auth0"]


def test_sin_coincidencia_es_sin_acceso_con_lo_que_tecleo(escenario):
    with pytest.raises(ForbiddenError, match="ana@petroil.com.mx"):
        _entrar(DbFalsa())


def test_persona_ya_ligada_a_otra_cuenta_no_se_religa(escenario):
    ana = _persona(id_auth0="auth0|otra")
    escenario["candidatos"] = [ana]
    db = DbFalsa()
    with pytest.raises(ForbiddenError, match="No tienes acceso"):
        _entrar(db)
    assert ana.id_auth0 == "auth0|otra"
    assert db.commits == 0


def test_dos_coincidencias_no_liga(escenario):
    escenario["candidatos"] = [_persona(1), _persona(2)]
    with pytest.raises(ForbiddenError, match="No tienes acceso"):
        _entrar(DbFalsa())


def test_unica_coincidencia_inactiva_avisa_cuenta_inactiva(escenario):
    escenario["candidatos"] = [_persona(activo=False)]
    with pytest.raises(ForbiddenError, match="inactiva"):
        _entrar(DbFalsa())


@pytest.mark.parametrize("estado_http", [429, 500])
def test_userinfo_falla_es_503(monkeypatch, estado_http):
    transporte = httpx.MockTransport(lambda _req: httpx.Response(estado_http))
    original = httpx.AsyncClient
    monkeypatch.setattr(auth0_service.httpx, "AsyncClient", lambda **kw: original(transport=transporte, **kw))
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(auth0_service._userinfo("token"))
