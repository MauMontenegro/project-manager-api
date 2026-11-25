"""Verificación de los tokens de Auth0 (login corporativo de Petroil).

Solo se acepta un access token firmado por el tenant (RS256, llave de su JWKS), emitido para esta API (`aud`) y
vigente. Las llaves se descargan una vez y se guardan en caché; no se consulta a Auth0 en cada petición.
"""
from functools import lru_cache
from typing import Any

import jwt

from app.core.config import settings
from app.core.exceptions import UnauthorizedError

SESION_INVALIDA = "Sesión inválida o expirada. Vuelve a iniciar sesión."


def emisor() -> str:
    """`https://<dominio>/`, aunque AUTH0_DOMAIN traiga el esquema o la diagonal final."""
    dominio = settings.AUTH0_DOMAIN.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    return f"https://{dominio}/"


@lru_cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{emisor()}.well-known/jwks.json", cache_keys=True)


def verificar_token(token: str) -> dict[str, Any]:
    """Claims del token, o `401`. Bloquea la primera vez (descarga del JWKS): llamarla fuera del event loop."""
    try:
        llave = _jwks().get_signing_key_from_jwt(token).key
        return jwt.decode(
            token, llave, algorithms=["RS256"], audience=settings.AUTH0_AUDIENCE, issuer=emisor(),
            options={"require": ["exp", "iss", "sub", "aud"]},
        )
    except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
        raise UnauthorizedError(SESION_INVALIDA) from exc
