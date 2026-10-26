"""Tiempo en reuniones desde Google Calendar (Mi perfil).

- Cada persona conecta su calendario con OAuth (solo lectura de eventos). El refresh token se guarda cifrado y solo
  se usa para leer sus propios eventos; al desconectar se revoca en Google.
- Las «Estadísticas de tiempo» de Google Calendar no tienen API: se recalculan con la misma regla. Cuenta como
  reunión un evento con hora (no de todo el día), no cancelado, de tipo normal (no «tiempo de concentración», «fuera
  de la oficina» ni ubicación de trabajo), con al menos otra persona invitada (las salas no cuentan) y que no
  rechazaste. Las reuniones que se enciman se cuentan una sola vez.
"""
import base64
import hashlib
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, ServiceUnavailableError
from app.core.security import EMISOR_LOCAL, Actor
from app.models.calendario_google import ConexionCalendario
from app.schemas.calendario_google import EstadoCalendario, ReunionesMes, SemanaReuniones
from app.services import calendario

AUTORIZAR = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOCAR = "https://oauth2.googleapis.com/revoke"
EVENTOS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
ALCANCE_EVENTOS = "https://www.googleapis.com/auth/calendar.events.readonly"
ALCANCES = f"openid email {ALCANCE_EVENTOS}"
AUDIENCIA_ESTADO = "calendario"
TIPOS_REUNION = {None, "default"}


def disponible() -> bool:
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET and settings.SECRET_KEY)


def _exigir_disponible() -> None:
    if not disponible():
        raise ServiceUnavailableError("La conexión con Google Calendar no está configurada en el servidor")


def _redireccion() -> str:
    base = (settings.API_URL_PUBLICA or "http://localhost:8000").rstrip("/")
    return f"{base}{settings.API_V1_PREFIX}/calendario/oauth/callback"


def _url_app(resultado: str) -> str:
    return f"{(settings.APP_URL or 'http://localhost:5173').rstrip('/')}/perfil?{urlencode({'calendario': resultado})}"


def _cifrador() -> Fernet:
    # Clave propia de esta función, derivada de SECRET_KEY (cambiar SECRET_KEY obliga a reconectar).
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"google-calendar:{settings.SECRET_KEY}".encode()).digest()))


def _persona(actor: Actor) -> int:
    if actor.id_usuario is None:
        raise BusinessRuleError("Tu sesión no está ligada a una persona del Equipo")
    return actor.id_usuario


# ---------- Conexión ----------
async def estado(db: AsyncSession, actor: Actor) -> EstadoCalendario:
    c = await db.get(ConexionCalendario, actor.id_usuario) if actor.id_usuario else None
    return EstadoCalendario(
        disponible=disponible(), conectado=c is not None, correo_google=c.correo_google if c else None,
        fecha_conexion=c.fecha_conexion if c else None,
    )


def url_conexion(actor: Actor) -> str:
    """Dirección de Google para autorizar. `state` firmado identifica a la persona al volver (10 minutos)."""
    _exigir_disponible()
    ahora = datetime.now(UTC)
    estado_firmado = jwt.encode(
        {"iss": EMISOR_LOCAL, "aud": AUDIENCIA_ESTADO, "sub": str(_persona(actor)), "iat": ahora, "exp": ahora + timedelta(minutes=10)},
        settings.SECRET_KEY, algorithm="HS256",
    )
    return f"{AUTORIZAR}?" + urlencode({
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID, "redirect_uri": _redireccion(), "response_type": "code",
        "scope": ALCANCES, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
        "login_hint": actor.correo or "", "state": estado_firmado,
    })


async def completar(db: AsyncSession, code: str | None, state: str | None, error: str | None) -> str:
    """Vuelta de Google: guarda la conexión y devuelve a qué página de la app redirigir."""
    if error or not code or not state:
        return _url_app("cancelado" if error == "access_denied" else "error")
    try:
        claims = jwt.decode(state, settings.SECRET_KEY, algorithms=["HS256"], audience=AUDIENCIA_ESTADO, issuer=EMISOR_LOCAL)
        id_usuario = int(claims["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return _url_app("error")

    async with httpx.AsyncClient(timeout=15) as cliente:
        r = await cliente.post(TOKEN, data={
            "code": code, "client_id": settings.GOOGLE_OAUTH_CLIENT_ID, "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
            "redirect_uri": _redireccion(), "grant_type": "authorization_code",
        })
    if r.status_code != 200:
        return _url_app("error")
    tokens = r.json()
    if ALCANCE_EVENTOS not in tokens.get("scope", "").split():
        return _url_app("sin_permiso")
    if not tokens.get("refresh_token"):
        return _url_app("error")
    # El id_token llega directo de Google por TLS en esta misma respuesta: basta leer el correo.
    correo = jwt.decode(tokens.get("id_token", ""), options={"verify_signature": False}).get("email", "") if tokens.get("id_token") else ""

    conexion = await db.get(ConexionCalendario, id_usuario) or ConexionCalendario(id_usuario=id_usuario)
    conexion.correo_google = correo or "—"
    conexion.refresh_token_cifrado = _cifrador().encrypt(tokens["refresh_token"].encode()).decode()
    conexion.fecha_conexion = datetime.now(UTC)
    db.add(conexion)
    await db.commit()
    return _url_app("conectado")


async def desconectar(db: AsyncSession, actor: Actor) -> None:
    conexion = await db.get(ConexionCalendario, _persona(actor))
    if conexion is None:
        return
    try:
        token = _cifrador().decrypt(conexion.refresh_token_cifrado.encode()).decode()
        async with httpx.AsyncClient(timeout=10) as cliente:
            await cliente.post(REVOCAR, data={"token": token})
    except (InvalidToken, httpx.HTTPError):
        pass  # Se borra igual; en Google se puede quitar desde la cuenta.
    await db.delete(conexion)
    await db.commit()


async def _token_acceso(db: AsyncSession, conexion: ConexionCalendario) -> str:
    try:
        refresh = _cifrador().decrypt(conexion.refresh_token_cifrado.encode()).decode()
    except InvalidToken:
        refresh = None
    if refresh:
        async with httpx.AsyncClient(timeout=15) as cliente:
            r = await cliente.post(TOKEN, data={
                "refresh_token": refresh, "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
                "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET, "grant_type": "refresh_token",
            })
        if r.status_code == 200:
            return r.json()["access_token"]
        if r.status_code >= 500:
            raise ServiceUnavailableError("Google no respondió; intenta de nuevo en un momento")
    # Permiso revocado o vencido: se olvida la conexión para ofrecer volver a conectar.
    await db.delete(conexion)
    await db.commit()
    raise BusinessRuleError("Tu conexión con Google Calendar ya no es válida. Vuelve a conectarla.")


# ---------- Reuniones ----------
def es_reunion(evento: dict) -> bool:
    if evento.get("status") == "cancelled" or "dateTime" not in evento.get("start", {}):
        return False
    if evento.get("eventType") not in TIPOS_REUNION:
        return False
    personas = [a for a in evento.get("attendees", []) if not a.get("resource")]
    if len(personas) < 2:
        return False
    yo = next((a for a in personas if a.get("self")), None)
    return yo is None or yo.get("responseStatus") != "declined"


def _unir(periodos: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    unidos: list[tuple[datetime, datetime]] = []
    for ini, fin in sorted(periodos):
        if unidos and ini <= unidos[-1][1]:
            unidos[-1] = (unidos[-1][0], max(unidos[-1][1], fin))
        else:
            unidos.append((ini, fin))
    return unidos


async def reuniones_mes(db: AsyncSession, actor: Actor, mes: str | None) -> ReunionesMes:
    _exigir_disponible()
    conexion = await db.get(ConexionCalendario, _persona(actor))
    if conexion is None:
        raise BusinessRuleError("Conecta tu Google Calendar para ver tu tiempo en reuniones")
    tz = calendario.zona()
    hoy = calendario.hoy()
    try:
        primero = date.fromisoformat(f"{mes}-01") if mes else hoy.replace(day=1)
    except ValueError as exc:
        raise BusinessRuleError("Mes no válido; usa AAAA-MM") from exc
    siguiente = (primero.replace(day=28) + timedelta(days=4)).replace(day=1)
    desde, hasta = datetime.combine(primero, time.min, tz), datetime.combine(siguiente, time.min, tz)

    token = await _token_acceso(db, conexion)
    eventos: list[dict] = []
    pagina = None
    async with httpx.AsyncClient(timeout=20) as cliente:
        while True:
            params = {
                "timeMin": desde.isoformat(), "timeMax": hasta.isoformat(), "singleEvents": "true", "maxResults": 2500,
                "fields": "nextPageToken,items(status,start,end,eventType,attendees(self,resource,responseStatus))",
            }
            if pagina:
                params["pageToken"] = pagina
            r = await cliente.get(EVENTOS, params=params, headers={"Authorization": f"Bearer {token}"})
            if r.status_code != 200:
                raise ServiceUnavailableError(f"Google Calendar respondió {r.status_code}; intenta de nuevo en un momento")
            datos = r.json()
            eventos += datos.get("items", [])
            pagina = datos.get("nextPageToken")
            if not pagina:
                break

    reuniones = [e for e in eventos if es_reunion(e)]
    periodos = []
    for e in reuniones:
        ini = max(datetime.fromisoformat(e["start"]["dateTime"]), desde)
        fin = min(datetime.fromisoformat(e["end"]["dateTime"]), hasta)
        if fin > ini:
            periodos.append((ini, fin))
    # Por semana (lunes), partiendo cada periodo en días locales para asignarlo a su semana.
    por_semana: dict[date, float] = defaultdict(float)
    total = 0.0
    for ini, fin in _unir(periodos):
        total += (fin - ini).total_seconds() / 3600
        cursor = ini.astimezone(tz)
        fin_local = fin.astimezone(tz)
        while cursor < fin_local:
            corte = min(fin_local, datetime.combine(cursor.date() + timedelta(days=1), time.min, tz))
            por_semana[cursor.date() - timedelta(days=cursor.weekday())] += (corte - cursor).total_seconds() / 3600
            cursor = corte
    lunes = primero - timedelta(days=primero.weekday())
    semanas = []
    while lunes < siguiente:
        semanas.append(SemanaReuniones(inicio=lunes, horas=round(por_semana.get(lunes, 0.0), 1)))
        lunes += timedelta(weeks=1)
    return ReunionesMes(
        mes=primero.strftime("%Y-%m"), horas=round(total, 1), reuniones=len(reuniones), semanas=semanas,
        correo_google=conexion.correo_google, calculado=calendario.ahora(),
    )
