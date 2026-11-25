"""Verificación de los tokens de Auth0 (login corporativo de Petroil).

Solo se acepta un access token firmado por el tenant (RS256, llave de su JWKS), emitido para esta API (`aud`) y
vigente. Las llaves se descargan una vez y se guardan en caché; no se consulta a Auth0 en cada petición.
"""
import time
from functools import lru_cache
from typing import Any

import jwt

from app.core.config import settings
from app.core.exceptions import UnauthorizedError

SESION_INVALIDA = "Sesión inválida o expirada. Vuelve a iniciar sesión."
# Un `kid` desconocido obliga a volver a descargar las llaves (Auth0 las rota), pero a lo más una vez por minuto:
# si no, cualquiera sin sesión haría que la API descargue el JWKS en cada petición.
RECARGA_MINIMA_S = 60
_ultima_recarga = float("-inf")


def emisor() -> str:
    """`https://<dominio>/`, aunque AUTH0_DOMAIN traiga el esquema o la diagonal final."""
    dominio = settings.AUTH0_DOMAIN.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    return f"https://{dominio}/"


@lru_cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{emisor()}.well-known/jwks.json", cache_keys=True, timeout=5)


def _llave(kid: str | None) -> Any:
    global _ultima_recarga
    for clave in _jwks().get_signing_keys():
        if clave.key_id == kid:
            return clave.key
    if time.monotonic() - _ultima_recarga < RECARGA_MINIMA_S:
        raise UnauthorizedError(SESION_INVALIDA)
    _ultima_recarga = time.monotonic()
    for clave in _jwks().get_signing_keys(refresh=True):
        if clave.key_id == kid:
            return clave.key
    raise UnauthorizedError(SESION_INVALIDA)


def verificar_token(token: str) -> dict[str, Any]:
    """Claims del token, o `401`. Puede descargar el JWKS (bloquea): llamarla fuera del event loop."""
    try:
        llave = _llave(jwt.get_unverified_header(token).get("kid"))
        return jwt.decode(
            token, llave, algorithms=["RS256"], audience=settings.AUTH0_AUDIENCE, issuer=emisor(),
            options={"require": ["exp", "iss", "sub", "aud"]},
        )
    except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
        raise UnauthorizedError(SESION_INVALIDA) from exc
