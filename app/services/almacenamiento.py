"""Archivos en Cloud Storage. La API entrega al navegador una URL de vida corta para subir (PUT) o descargar (GET);
cómo se mueve el archivo depende de las credenciales de Google (las de aplicación por defecto):

- `firmado` (GKE con Workload Identity, o cualquier cuenta de servicio): URLs firmadas V4 directo al bucket; el
  archivo no pasa por la API. Si las credenciales no traen llave, se firma con la API de IAM (`signBlob`), así que no
  hace falta ningún archivo de llave.
- `api` (en local con `gcloud auth application-default login`, donde no se usan cuentas de servicio): las URLs apuntan
  a esta API con un token propio de vida corta, y la API transmite el archivo hacia o desde el bucket con las
  credenciales de la persona.

`DOCUMENTOS_MODO=auto` elige según las credenciales. El cliente de Cloud Storage es síncrono: cada llamada corre en
un hilo aparte.
"""
import asyncio
import secrets
import tempfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from urllib.parse import quote

import google.auth
import google.auth.transport.requests
import google.oauth2.credentials
import jwt
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.auth.credentials import Signing
from google.cloud import storage

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError, ServiceUnavailableError

VIGENCIA_SUBIDA = timedelta(minutes=15)
VIGENCIA_DESCARGA = timedelta(minutes=5)
_ALCANCE = ["https://www.googleapis.com/auth/cloud-platform"]
_TROZO = 1024 * 1024
# Sin SECRET_KEY (solo en desarrollo sin login) los tokens valen mientras viva el proceso.
_CLAVE = settings.SECRET_KEY or secrets.token_urlsafe(48)
_EMISOR = "petroil-pm-documentos"


def habilitado() -> bool:
    return bool(settings.DOCUMENTOS_BUCKET)


@lru_cache
def _cliente() -> tuple[storage.Client, google.auth.credentials.Credentials]:
    credenciales, proyecto = google.auth.default(scopes=_ALCANCE)
    return storage.Client(project=settings.DOCUMENTOS_PROYECTO_GCP or proyecto, credentials=credenciales), credenciales


def _bucket() -> storage.Bucket:
    if not habilitado():
        raise ServiceUnavailableError("Los documentos no están configurados (falta DOCUMENTOS_BUCKET)")
    return _cliente()[0].bucket(settings.DOCUMENTOS_BUCKET)


@lru_cache
def modo() -> str:
    """`firmado` o `api` (ver el módulo)."""
    if settings.DOCUMENTOS_MODO in ("firmado", "api"):
        return settings.DOCUMENTOS_MODO
    credenciales = _cliente()[1]
    # Una persona (usuario de Google) no puede firmar URLs; una cuenta de servicio sí.
    return "api" if isinstance(credenciales, google.oauth2.credentials.Credentials) and not settings.DOCUMENTOS_FIRMA_SA else "firmado"


# ---------- Modo firmado: URLs V4 directo al bucket ----------

def _firma() -> dict:
    """Argumentos de `generate_signed_url` según lo que puedan hacer las credenciales."""
    credenciales = _cliente()[1]
    if isinstance(credenciales, Signing) and not settings.DOCUMENTOS_FIRMA_SA:
        return {"credentials": credenciales}
    if not credenciales.valid:
        credenciales.refresh(google.auth.transport.requests.Request())
    cuenta = settings.DOCUMENTOS_FIRMA_SA or getattr(credenciales, "service_account_email", None)
    if not cuenta or cuenta == "default":
        raise ServiceUnavailableError("Las credenciales de Google no pueden firmar URLs: usa DOCUMENTOS_MODO=api")
    return {"service_account_email": cuenta, "access_token": credenciales.token}


def _url_subida_firmada(ruta: str, content_type: str, tamano: int) -> tuple[str, dict[str, str]]:
    # El rango de tamaño va firmado: el bucket rechaza un archivo distinto al declarado.
    encabezados = {"Content-Type": content_type, "x-goog-content-length-range": f"{tamano},{tamano}"}
    url = _bucket().blob(ruta).generate_signed_url(
        version="v4", method="PUT", expiration=VIGENCIA_SUBIDA, content_type=content_type,
        headers={"x-goog-content-length-range": encabezados["x-goog-content-length-range"]}, **_firma(),
    )
    return url, encabezados


def _disposicion(nombre: str, en_linea: bool) -> str:
    return f"{'inline' if en_linea else 'attachment'}; filename*=UTF-8''{quote(nombre)}"


def _url_descarga_firmada(ruta: str, nombre: str, content_type: str, en_linea: bool) -> str:
    return _bucket().blob(ruta).generate_signed_url(
        version="v4", method="GET", expiration=VIGENCIA_DESCARGA, response_type=content_type,
        response_disposition=_disposicion(nombre, en_linea), **_firma(),
    )


# ---------- Modo api: token propio y la API transmite el archivo ----------

def _token(uso: str, vigencia: timedelta, **datos) -> str:
    ahora = datetime.now(UTC)
    return jwt.encode({"iss": _EMISOR, "aud": uso, "iat": ahora, "exp": ahora + vigencia, **datos}, _CLAVE, algorithm="HS256")


def _leer_token(token: str, uso: str) -> dict:
    try:
        return jwt.decode(token, _CLAVE, algorithms=["HS256"], audience=uso, issuer=_EMISOR)
    except jwt.PyJWTError as exc:
        raise NotFoundError("El enlace no existe o ya venció") from exc


def _url_api(token: str) -> str:
    base = (settings.API_URL_PUBLICA or "http://localhost:8000").rstrip("/")
    return f"{base}{settings.API_V1_PREFIX}/documentos/archivo/{token}"


def _subir_archivo(ruta: str, archivo, tamano: int, content_type: str) -> None:
    try:
        # Generación 0: solo si aún no existe (el mismo enlace no reemplaza un archivo ya subido).
        _bucket().blob(ruta).upload_from_file(archivo, size=tamano, content_type=content_type, if_generation_match=0)
    except PreconditionFailed as exc:
        raise ConflictError("Este archivo ya se subió") from exc


async def recibir(token: str, partes: AsyncIterator[bytes]) -> None:
    """PUT del navegador en modo `api`: guarda el cuerpo en el bucket si mide exactamente lo declarado."""
    datos = _leer_token(token, "subida")
    esperado = datos["tamano"]
    with tempfile.SpooledTemporaryFile(max_size=8 * _TROZO) as archivo:
        recibido = 0
        async for parte in partes:
            recibido += len(parte)
            if recibido > esperado:
                raise BusinessRuleError("El archivo es más grande de lo declarado")
            archivo.write(parte)
        if recibido != esperado:
            raise BusinessRuleError("El archivo no llegó completo; vuelve a subirlo")
        archivo.seek(0)
        await asyncio.to_thread(_subir_archivo, datos["ruta"], archivo, esperado, datos["ct"])


async def entregar(token: str) -> tuple[AsyncIterator[bytes], dict[str, str], str]:
    """GET del navegador en modo `api`: (trozos del archivo, encabezados, tipo)."""
    datos = _leer_token(token, "descarga")
    try:
        lector = await asyncio.to_thread(_bucket().blob(datos["ruta"]).open, "rb", chunk_size=_TROZO)
    except NotFound as exc:
        raise NotFoundError("El archivo ya no existe") from exc

    async def trozos() -> AsyncIterator[bytes]:
        try:
            while trozo := await asyncio.to_thread(lector.read, _TROZO):
                yield trozo
        finally:
            await asyncio.to_thread(lector.close)

    encabezados = {
        "Content-Disposition": _disposicion(datos["nombre"], datos["en_linea"]),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    }
    # Lo que se abre en el navegador no puede ejecutar nada con el origen de la API. El visor de PDF de Chrome no
    # carga bajo `sandbox`; los PDF ya corren aislados en él.
    if datos["ct"] != "application/pdf":
        encabezados["Content-Security-Policy"] = "sandbox"
    return trozos(), encabezados, datos["ct"]


# ---------- Comunes ----------

def _tamano(ruta: str) -> int | None:
    blob = _bucket().get_blob(ruta)
    return None if blob is None else blob.size


def _borrar(rutas: list[str]) -> None:
    bucket = _bucket()
    for ruta in rutas:
        try:
            bucket.blob(ruta).delete()
        except NotFound:
            pass


def _borrar_prefijo(prefijo: str) -> None:
    for blob in _cliente()[0].list_blobs(settings.DOCUMENTOS_BUCKET, prefix=prefijo):
        blob.delete()


async def url_subida(ruta: str, content_type: str, tamano: int) -> tuple[str, dict[str, str]]:
    """URL para un `PUT` del archivo y los encabezados que el navegador debe enviar tal cual."""
    if await asyncio.to_thread(modo) == "api":
        token = _token("subida", VIGENCIA_SUBIDA, ruta=ruta, ct=content_type, tamano=tamano)
        return _url_api(token), {"Content-Type": content_type}
    return await asyncio.to_thread(_url_subida_firmada, ruta, content_type, tamano)


async def url_descarga(ruta: str, nombre: str, content_type: str, en_linea: bool = False) -> str:
    if await asyncio.to_thread(modo) == "api":
        return _url_api(_token("descarga", VIGENCIA_DESCARGA, ruta=ruta, nombre=nombre, ct=content_type, en_linea=en_linea))
    return await asyncio.to_thread(_url_descarga_firmada, ruta, nombre, content_type, en_linea)


async def tamano(ruta: str) -> int | None:
    """Tamaño del objeto en bytes; `None` si no existe (aún no se subió)."""
    return await asyncio.to_thread(_tamano, ruta)


async def borrar(*rutas: str) -> None:
    if habilitado() and rutas:
        await asyncio.to_thread(_borrar, list(rutas))


async def borrar_prefijo(prefijo: str) -> None:
    if habilitado():
        await asyncio.to_thread(_borrar_prefijo, prefijo)
