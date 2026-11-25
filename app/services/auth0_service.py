"""Quién es la persona que entra con su cuenta corporativa (Auth0).

Se reconoce por `usuario.id_auth0`. En su primer acceso todavía no está ligada: se piden sus datos a `/userinfo` del
tenant y se busca en el Equipo por correo y, si no, por número de empleado (la conexión de empleados a veces trae el
número en `email` o `username`, como `100` + el número a 4 dígitos). Se liga solo si hay exactamente una persona
activa y sin otra cuenta; nunca por nombre ni RFC.

Se confía en el correo aunque `email_verified` sea falso: la aplicación de Auth0 solo tiene la conexión
`petroil-employees`, sin registro abierto (verificado el 2026-11-25 en su configuración pública), así que el correo lo
pone Petroil al crear la cuenta y nadie lo puede elegir. Si se habilita otra conexión con registro en esa aplicación,
hay que volver a exigir `email_verified`. La liga por número (AUTH0_LIGAR_POR_NUMERO) sigue apagada: en `/userinfo`
no viene un número confiable.
"""
from dataclasses import dataclass

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth0 import emisor
from app.core.config import settings
from app.core.exceptions import ForbiddenError, ServiceUnavailableError
from app.models.enums import TipoRecurso
from app.models.equipo import Bitacora
from app.models.organizacion import Usuario

CUENTA_INACTIVA = "Tu cuenta está inactiva en el Equipo. Habla con el Administrador."
SIN_RESPUESTA = "No se pudo consultar tu cuenta corporativa. Intenta de nuevo en un minuto."


@dataclass(frozen=True)
class Identificadores:
    correo: str | None
    numero: str | None
    # Lo que la persona tecleó al entrar, para decirle con qué cuenta lo intentó.
    mostrado: str


def normalizar_numero(valor: str) -> str:
    """`1001234` → `1234` (usuario de la conexión de empleados); sin espacios ni ceros a la izquierda."""
    v = valor.strip()
    if len(v) == 7 and v.isdigit() and v.startswith("100"):
        v = v[3:]
    return v.lstrip("0") or "0"


def identificadores(info: dict, por_numero: bool = False) -> Identificadores:
    email = str(info.get("email") or "").strip()
    username = str(info.get("username") or "").strip()
    correo = email.lower() if "@" in email else None
    numero = next((normalizar_numero(v) for v in (email, username) if v.isdigit()), None) if por_numero else None
    return Identificadores(correo=correo, numero=numero, mostrado=email or username or str(info.get("name") or ""))


def elegible(u: Usuario) -> bool:
    """Se puede ligar: persona activa (no un activo) que aún no tiene otra cuenta."""
    return bool(u.activo) and u.tipo_recurso != TipoRecurso.ACTIVO.value and u.id_auth0 is None


def _sin_acceso(mostrado: str) -> ForbiddenError:
    return ForbiddenError(
        f"No tienes acceso a este sistema. Entraste como {mostrado or 'una cuenta sin correo'}; "
        "pide al Administrador que te registre en el Equipo."
    )


async def _userinfo(token: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as cliente:
            r = await cliente.get(f"{emisor()}userinfo", headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ServiceUnavailableError(SIN_RESPUESTA) from exc


async def _candidatos(db: AsyncSession, ident: Identificadores) -> list[Usuario]:
    if ident.correo:
        por_correo = list(await db.scalars(select(Usuario).where(func.lower(Usuario.correo) == ident.correo)))
        if por_correo:
            return por_correo
    if ident.numero:
        con_numero = await db.scalars(select(Usuario).where(Usuario.numero_empleado.is_not(None)))
        return [u for u in con_numero if normalizar_numero(u.numero_empleado) == ident.numero]
    return []


async def _por_cuenta(db: AsyncSession, sub: str) -> Usuario | None:
    return await db.scalar(select(Usuario).where(Usuario.id_auth0 == sub))


async def persona_de(db: AsyncSession, sub: str, token: str) -> Usuario:
    """La persona del Equipo de esta cuenta; la liga en su primer acceso. `403` si no tiene acceso."""
    usuario = await _por_cuenta(db, sub)
    if usuario is not None:
        if not usuario.activo or usuario.tipo_recurso == TipoRecurso.ACTIVO.value:
            raise ForbiddenError(CUENTA_INACTIVA)
        return usuario

    ident = identificadores(await _userinfo(token), por_numero=settings.AUTH0_LIGAR_POR_NUMERO)
    candidatos = await _candidatos(db, ident)
    elegibles = [u for u in candidatos if elegible(u)]
    if len(elegibles) != 1:
        if any(not u.activo and u.id_auth0 is None for u in candidatos):
            raise ForbiddenError(CUENTA_INACTIVA)
        raise _sin_acceso(ident.mostrado)

    usuario = elegibles[0]
    usuario.id_auth0 = sub
    db.add(Bitacora(
        id_actor=usuario.id_usuario, actor_nombre=usuario.nombre, entidad="usuario", id_entidad=usuario.id_usuario,
        id_usuario_afectado=usuario.id_usuario, accion="auth0", resumen="Ligó su cuenta corporativa",
    ))
    await db.commit()
    return usuario
