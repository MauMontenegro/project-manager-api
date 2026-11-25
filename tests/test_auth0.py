"""Verificación de los tokens de Auth0: solo pasan los que firmó el tenant para esta API y siguen vigentes."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core import auth0
from app.core.config import settings
from app.core.exceptions import UnauthorizedError

DOMINIO = "petroil-dev.auth0.com"
AUDIENCE = "https://api.petroil.dev/v1/project-manager"
LLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTRA_LLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def tenant(monkeypatch):
    monkeypatch.setattr(settings, "AUTH0_DOMAIN", DOMINIO)
    monkeypatch.setattr(settings, "AUTH0_AUDIENCE", AUDIENCE)
    # El JWKS del tenant: la llave pública de LLAVE con kid "k1". Cuenta las descargas forzadas.
    jwks = JwksFalso()
    monkeypatch.setattr(auth0, "_jwks", lambda: jwks)
    monkeypatch.setattr(auth0, "_ultima_recarga", float("-inf"))
    return jwks


class JwksFalso:
    def __init__(self):
        self.recargas = 0

    def get_signing_keys(self, refresh: bool = False):
        self.recargas += refresh
        return [SimpleNamespace(key_id="k1", key=LLAVE.public_key())]


def _token(llave=LLAVE, algoritmo="RS256", kid="k1", **cambios) -> str:
    claims = {
        "iss": f"https://{DOMINIO}/", "aud": AUDIENCE, "sub": "auth0|abc",
        "exp": datetime.now(UTC) + timedelta(hours=1), **cambios,
    }
    return jwt.encode(claims, llave, algorithm=algoritmo, headers={"kid": kid})


def test_token_valido_devuelve_claims():
    assert auth0.verificar_token(_token())["sub"] == "auth0|abc"


def test_audience_distinto_es_401():
    with pytest.raises(UnauthorizedError):
        auth0.verificar_token(_token(aud="https://api.petroil.dev/v1/vigilancia-otra"))


def test_issuer_distinto_es_401():
    with pytest.raises(UnauthorizedError):
        auth0.verificar_token(_token(iss="https://otro-tenant.auth0.com/"))


def test_token_vencido_es_401():
    with pytest.raises(UnauthorizedError):
        auth0.verificar_token(_token(exp=datetime.now(UTC) - timedelta(minutes=1)))


def test_firmado_con_otra_llave_es_401():
    with pytest.raises(UnauthorizedError):
        auth0.verificar_token(_token(llave=OTRA_LLAVE))


def test_hs256_es_401():
    with pytest.raises(UnauthorizedError):
        auth0.verificar_token(_token(llave="x" * 48, algoritmo="HS256"))


@pytest.mark.parametrize("dominio", ["petroil-dev.auth0.com", "https://petroil-dev.auth0.com", "petroil-dev.auth0.com/"])
def test_emisor_normaliza_dominio(monkeypatch, dominio):
    monkeypatch.setattr(settings, "AUTH0_DOMAIN", dominio)
    assert auth0.emisor() == "https://petroil-dev.auth0.com/"


def test_kid_desconocido_recarga_las_llaves_una_sola_vez(tenant):
    # Tokens con kid inventado no deben obligar a descargar el JWKS en cada petición.
    for _ in range(5):
        with pytest.raises(UnauthorizedError):
            auth0.verificar_token(_token(kid="inventado"))
    assert tenant.recargas == 1


def test_token_valido_no_recarga_las_llaves(tenant):
    auth0.verificar_token(_token())
    assert tenant.recargas == 0
