"""Cómo decide la API quién hace la petición: token de Auth0, token del asistente y «Ver como»."""
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest

from app.core import security
from app.core.config import settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.models.enums import Departamento, RolSistema, TipoRecurso
from app.models.organizacion import Usuario
from app.services import auth0_service

ADMIN = Usuario(id_usuario=1, nombre="Admin", correo="admin@petroil.com.mx", rol=RolSistema.ADMINISTRADOR.value,
                departamento=Departamento.DIRECCION.value, activo=True, tipo_recurso=TipoRecurso.INTERNO.value)
ANA = Usuario(id_usuario=2, nombre="Ana", correo="ana@petroil.com.mx", rol=RolSistema.USUARIO.value,
              departamento=Departamento.DIRECCION.value, activo=True, tipo_recurso=TipoRecurso.INTERNO.value)


class DbFalsa:
    async def get(self, _modelo, id_usuario):
        return {1: ADMIN, 2: ANA}.get(id_usuario)


@pytest.fixture(autouse=True)
def auth(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(security, "verificar_token", lambda token: {"sub": f"auth0|{token[-1]}"})

    async def persona_de(_db, sub, _token):
        return {"auth0|1": ADMIN, "auth0|2": ANA}[sub]

    monkeypatch.setattr(auth0_service, "persona_de", persona_de)


def _actor(token, metodo="GET", ruta="/api/v1/sesion", ver_como=None):
    peticion = SimpleNamespace(url=SimpleNamespace(path=ruta), method=metodo)
    return asyncio.run(security.get_actor(peticion, DbFalsa(), f"Bearer {token}", ver_como))


def _rs256(id_usuario: int) -> str:
    # El contenido no importa: verificar_token es falso. Solo debe ir por la rama de Auth0 (alg RS256).
    return jwt.encode({"sub": "x"}, "x", algorithm="HS256").replace(
        jwt.utils.base64url_encode(b'{"alg":"HS256","typ":"JWT"}').decode(),
        jwt.utils.base64url_encode(b'{"alg":"RS256","typ":"JWT"}').decode(),
    ) + str(id_usuario)


def _asistente(id_usuario=2, clave=None, **cambios) -> str:
    ahora = datetime.now(UTC)
    claims = {"iss": security.EMISOR_LOCAL, "sub": str(id_usuario), "iat": ahora, "exp": ahora + timedelta(minutes=5),
              "scope": security.ALCANCE_ASISTENTE, **cambios}
    return jwt.encode(claims, clave or settings.SECRET_KEY, algorithm="HS256")


def test_token_de_auth0_es_la_persona_ligada():
    actor = _actor(_rs256(2))
    assert actor.id_usuario == 2
    assert not actor.asistente


def test_token_del_asistente_solo_consulta():
    assert _actor(_asistente()).asistente
    with pytest.raises(ForbiddenError):
        _actor(_asistente(), metodo="POST", ruta="/api/v1/proyectos")


def test_hs256_firmado_con_otra_clave_es_401():
    with pytest.raises(UnauthorizedError):
        _actor(_asistente(clave="otra" * 12))


def test_hs256_sin_alcance_del_asistente_es_401():
    with pytest.raises(UnauthorizedError):
        _actor(_asistente(scope=None))


def test_ver_como_con_sesion_de_auth0_es_solo_lectura():
    actor = _actor(_rs256(1), ver_como="2")
    assert actor.id_usuario == 2
    assert actor.vista_de == "Admin"
    with pytest.raises(ForbiddenError):
        _actor(_rs256(1), metodo="PATCH", ruta="/api/v1/usuarios/2", ver_como="2")


def test_asistente_no_puede_usar_ver_como():
    with pytest.raises(ForbiddenError):
        _actor(_asistente(id_usuario=1), ver_como="2")
