"""Envío de reportes a Google Chat.

- Canal: un espacio de Google Chat, por su webhook entrante (lo registra el Administrador). La URL lleva la clave
  del webhook: se guarda en la base y nunca se devuelve completa.
- Se envía siempre el dashboard completo como informe PDF (informe_service). Google Chat no acepta adjuntos por
  webhook: el mensaje es una tarjeta con los indicadores y el botón para descargar el PDF por su enlace.
- Los datos se calculan con el alcance de quien envía (o del dueño, en los programados): un Gerente nunca manda
  información de otro departamento.
- Programados: diarios o semanales (días de la semana) o mensuales (día del mes), a una hora local. El programador
  revisa cada minuto; antes de enviar, «reclama» el envío moviendo su próximo envío, así dos instancias de la API
  no lo mandan dos veces.
"""
import asyncio
import calendar
import logging
import re
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.enums import Departamento, RolSistema
from app.models.organizacion import Usuario
from app.models.reporte import CanalChat, DashboardReporte, EnvioReporte
from app.schemas.envio import (
    CanalChatIn, CanalChatRead, CanalChatUpdate, EnvioAhora, EnvioIn, EnvioRead, EnvioUpdate, ResultadoEjecucion,
    ResultadoEnvio,
)
from app.services import calendario, dashboard_service, informe_service, reporte_service

log = logging.getLogger(__name__)

MSG_CANALES = "Solo el Administrador o el Director pueden registrar o cambiar los canales de Google Chat"
# Solo webhooks entrantes de Google Chat: la API no debe poder llamar a cualquier dirección.
WEBHOOK = re.compile(r"^https://chat\.googleapis\.com/v1/spaces/([A-Za-z0-9_-]+)/messages\?(?=.*\bkey=)(?=.*\btoken=)[^\s]+$")
DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


# ---------- Canales ----------
def _espacio(url: str) -> str:
    m = WEBHOOK.match(url)
    return m.group(1) if m else "?"


def _validar_webhook(url: str) -> str:
    url = url.strip()
    if not WEBHOOK.match(url):
        raise BusinessRuleError(
            "No es un webhook de Google Chat. En el espacio: Apps e integraciones → Webhooks → Agregar, y copia la URL "
            "completa (https://chat.googleapis.com/v1/spaces/…/messages?key=…&token=…)"
        )
    return url


def _canal_read(c: CanalChat) -> CanalChatRead:
    return CanalChatRead(id_canal=c.id_canal, nombre=c.nombre, espacio=_espacio(c.webhook_url), fecha_creacion=c.fecha_creacion)


async def listar_canales(db: AsyncSession, actor: Actor) -> list[CanalChatRead]:
    reporte_service.alcance(actor)
    return [_canal_read(c) for c in await db.scalars(select(CanalChat).order_by(CanalChat.nombre))]


async def _canal(db: AsyncSession, id_canal: int) -> CanalChat:
    canal = await db.get(CanalChat, id_canal)
    if canal is None:
        raise NotFoundError(f"Canal con id {id_canal} no existe")
    return canal


async def crear_canal(db: AsyncSession, actor: Actor, data: CanalChatIn) -> CanalChatRead:
    exigir(actor.alcance_total, MSG_CANALES)
    canal = CanalChat(nombre=data.nombre.strip(), webhook_url=_validar_webhook(data.webhook_url))
    db.add(canal)
    await db.commit()
    await db.refresh(canal)
    return _canal_read(canal)


async def actualizar_canal(db: AsyncSession, actor: Actor, id_canal: int, data: CanalChatUpdate) -> CanalChatRead:
    exigir(actor.alcance_total, MSG_CANALES)
    canal = await _canal(db, id_canal)
    if data.nombre:
        canal.nombre = data.nombre.strip()
    if data.webhook_url:
        canal.webhook_url = _validar_webhook(data.webhook_url)
    await db.commit()
    return _canal_read(canal)


async def eliminar_canal(db: AsyncSession, actor: Actor, id_canal: int) -> None:
    """Sus envíos programados se borran con él."""
    exigir(actor.alcance_total, MSG_CANALES)
    await db.delete(await _canal(db, id_canal))
    await db.commit()


async def probar_canal(db: AsyncSession, actor: Actor, id_canal: int) -> ResultadoEnvio:
    exigir(actor.alcance_total, MSG_CANALES)
    canal = await _canal(db, id_canal)
    error = await _publicar(canal.webhook_url, {
        "text": f"✅ *{settings.APP_NAME}* quedó conectado a este espacio. Aquí llegarán los reportes de la DTI."
    })
    return ResultadoEnvio(enviado=error is None, widgets=0, error=error, fecha=calendario.ahora())


async def _publicar(url: str, mensaje: dict) -> str | None:
    """Publica en el webhook; devuelve el error (para mostrarlo) o None."""
    try:
        async with httpx.AsyncClient(timeout=15) as cliente:
            r = await cliente.post(url, json=mensaje, headers={"Content-Type": "application/json; charset=UTF-8"})
    except httpx.HTTPError as exc:
        return f"No se pudo conectar con Google Chat: {exc.__class__.__name__}"
    if r.status_code >= 400:
        try:
            detalle = r.json().get("error", {}).get("message") or r.text
        except ValueError:
            detalle = r.text
        return f"Google Chat respondió {r.status_code}: {detalle[:300]}"
    return None


# ---------- Mensaje ----------
def _esc(texto: str) -> str:
    return texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _tarjeta(datos: informe_service.DatosInforme, enlace: str, expira: datetime) -> dict:
    """Tarjeta del informe: sus indicadores de un vistazo y el botón para descargar el PDF completo."""
    indicadores = [
        f"<b>{informe_service.valor(b.resultado.totales[0], b.resultado.medidas[0].unidad)}</b>  {_esc(b.widget.titulo)}"
        for b in datos.bloques if b.resultado and (b.widget.tipo == "kpi" or not b.widget.consulta.agrupar_por)
    ][:8]
    graficas = sum(1 for b in datos.bloques if b.widget.tipo != "kpi" and b.widget.consulta.agrupar_por)
    secciones = []
    if indicadores:
        secciones.append({"header": "Indicadores", "widgets": [{"textParagraph": {"text": "<br>".join(indicadores)}}]})
    botones = [{"text": "Descargar informe (PDF)", "onClick": {"openLink": {"url": enlace}}}]
    if settings.APP_URL:
        botones.append({"text": "Abrir en la app", "onClick": {"openLink": {"url": f"{settings.APP_URL.rstrip('/')}/reportes?d={datos.id_dashboard}"}}})
    secciones.append({"widgets": [
        {"textParagraph": {"text": (
            f"Informe completo con {len(datos.bloques)} widgets ({graficas} gráficas y tablas). "
            f"<font color=\"#667085\">El enlace vence el {expira.astimezone(calendario.zona()):%d/%m/%Y}.</font>"
        )}},
        {"buttonList": {"buttons": botones}},
    ]})
    return {
        "cardsV2": [{
            "cardId": f"informe-{datos.id_dashboard}",
            "card": {
                "header": {
                    "title": f"📊 {datos.nombre}",
                    "subtitle": f"{datos.alcance} · {datos.periodo} · {datos.fecha:%d/%m/%Y %H:%M} · {datos.autor}",
                },
                "sections": secciones,
            },
        }],
    }


async def _enviar(db: AsyncSession, actor: Actor, dashboard: DashboardReporte, canal: CanalChat) -> ResultadoEnvio:
    """Genera el informe PDF del dashboard completo, lo publica por enlace y lo anuncia en el espacio."""
    pdf, datos = await informe_service.generar(db, actor, dashboard)
    enlace, expira = await informe_service.publicar(db, pdf, datos)
    error = await _publicar(canal.webhook_url, _tarjeta(datos, enlace, expira))
    return ResultadoEnvio(enviado=error is None, widgets=len(datos.bloques), error=error, fecha=calendario.ahora(), enlace=enlace)


async def enviar_ahora(db: AsyncSession, actor: Actor, data: EnvioAhora) -> ResultadoEnvio:
    dashboard = await dashboard_service.obtener(db, actor, data.id_dashboard)
    return await _enviar(db, actor, dashboard, await _canal(db, data.id_canal))


# ---------- Programación ----------
def _aplica(e: EnvioReporte, dia: date) -> bool:
    if e.frecuencia == "Mensual":
        return dia.day == min(e.dia_mes or 1, calendar.monthrange(dia.year, dia.month)[1])
    return dia.weekday() in (e.dias_semana or [])


def siguiente(e: EnvioReporte, despues: datetime) -> datetime | None:
    """Primer momento programado posterior a `despues` (en la zona horaria de la empresa)."""
    tz = calendario.zona()
    hoy = despues.astimezone(tz).date()
    for k in range(0, 400):
        dia = hoy + timedelta(days=k)
        if _aplica(e, dia):
            momento = datetime.combine(dia, e.hora, tz)
            if momento > despues:
                return momento
    return None


def _programa(e: EnvioReporte) -> str:
    hora = f"{e.hora:%H:%M}"
    if e.frecuencia == "Mensual":
        return f"El día {e.dia_mes} de cada mes a las {hora}" + (" (o el último día)" if (e.dia_mes or 0) > 28 else "")
    dias = sorted(set(e.dias_semana or []))
    if dias == [0, 1, 2, 3, 4]:
        texto = "Lunes a viernes"
    elif dias == list(range(7)):
        texto = "Todos los días"
    else:
        texto = ", ".join(DIAS[d] for d in dias)
    return f"{texto} a las {hora}"


def _validar_programa(e: EnvioReporte) -> None:
    if e.frecuencia == "Mensual":
        if not e.dia_mes:
            raise BusinessRuleError("Elige el día del mes")
        e.dias_semana = []
    else:
        if not e.dias_semana or any(d not in range(7) for d in e.dias_semana):
            raise BusinessRuleError("Elige al menos un día de la semana")
        e.dias_semana = sorted(set(e.dias_semana))
        e.dia_mes = None


async def _envio_read(db: AsyncSession, e: EnvioReporte) -> EnvioRead:
    usuario = await db.get(Usuario, e.id_usuario)
    dashboard = await db.get(DashboardReporte, e.id_dashboard)
    canal = await db.get(CanalChat, e.id_canal)
    return EnvioRead(
        id_envio=e.id_envio, nombre=e.nombre, id_usuario=e.id_usuario, usuario_nombre=usuario.nombre if usuario else "—",
        id_dashboard=e.id_dashboard, dashboard_nombre=dashboard.nombre if dashboard else "—", id_canal=e.id_canal,
        canal_nombre=canal.nombre if canal else "—", frecuencia=e.frecuencia, hora=e.hora,
        dias_semana=list(e.dias_semana or []), dia_mes=e.dia_mes, activo=e.activo, programa=_programa(e),
        proximo_envio=e.proximo_envio if e.activo else None, ultimo_envio=e.ultimo_envio, ultimo_error=e.ultimo_error,
    )


async def listar_envios(db: AsyncSession, actor: Actor) -> list[EnvioRead]:
    """Los propios; el Administrador, todos."""
    reporte_service.alcance(actor)
    stmt = select(EnvioReporte).order_by(EnvioReporte.nombre)
    if not actor.alcance_total:
        stmt = stmt.where(EnvioReporte.id_usuario == actor.id_usuario)
    return [await _envio_read(db, e) for e in await db.scalars(stmt)]


async def _envio(db: AsyncSession, actor: Actor, id_envio: int) -> EnvioReporte:
    reporte_service.alcance(actor)
    e = await db.get(EnvioReporte, id_envio)
    if e is None or not (actor.alcance_total or e.id_usuario == actor.id_usuario):
        raise NotFoundError(f"Envío con id {id_envio} no existe")
    return e


async def crear_envio(db: AsyncSession, actor: Actor, data: EnvioIn) -> EnvioRead:
    reporte_service.alcance(actor)
    if actor.id_usuario is None:
        raise BusinessRuleError("Tu sesión no está ligada a una persona del Equipo: no puedes programar envíos")
    await dashboard_service.obtener(db, actor, data.id_dashboard)
    await _canal(db, data.id_canal)
    e = EnvioReporte(id_usuario=actor.id_usuario, **data.model_dump())
    e.nombre = e.nombre.strip()
    _validar_programa(e)
    e.proximo_envio = siguiente(e, calendario.ahora())
    db.add(e)
    await db.commit()
    await db.refresh(e)
    return await _envio_read(db, e)


async def actualizar_envio(db: AsyncSession, actor: Actor, id_envio: int, data: EnvioUpdate) -> EnvioRead:
    e = await _envio(db, actor, id_envio)
    cambios = data.model_dump(exclude_unset=True)
    dueno = await _dueno(db, e) if e.id_usuario != actor.id_usuario else actor
    if "id_dashboard" in cambios and data.id_dashboard is not None:
        await dashboard_service.obtener(db, dueno, data.id_dashboard)
    if "id_canal" in cambios and data.id_canal is not None:
        await _canal(db, data.id_canal)
    for campo, valor in cambios.items():
        if valor is not None or campo == "dia_mes":
            setattr(e, campo, valor.strip() if campo == "nombre" else valor)
    _validar_programa(e)
    e.proximo_envio = siguiente(e, calendario.ahora())
    if "activo" in cambios and data.activo:
        e.ultimo_error = None
    await db.commit()
    await db.refresh(e)
    return await _envio_read(db, e)


async def eliminar_envio(db: AsyncSession, actor: Actor, id_envio: int) -> None:
    await db.delete(await _envio(db, actor, id_envio))
    await db.commit()


async def _dueno(db: AsyncSession, e: EnvioReporte) -> Actor:
    """El dueño del envío como actor: sus datos se calculan con su alcance de hoy (si cambió de rol, cambia)."""
    u = await db.get(Usuario, e.id_usuario)
    if u is None or not u.activo:
        raise BusinessRuleError("La persona que programó este envío ya no está activa")
    return Actor(
        id_usuario=u.id_usuario, nombre=u.nombre, correo=u.correo, rol=RolSistema(u.rol),
        departamento=Departamento(u.departamento) if u.departamento else None,
    )


async def _ejecutar(db: AsyncSession, e: EnvioReporte) -> ResultadoEnvio:
    try:
        dueno = await _dueno(db, e)
        dashboard = await dashboard_service.obtener(db, dueno, e.id_dashboard)
        resultado = await _enviar(db, dueno, dashboard, await _canal(db, e.id_canal))
    except (BusinessRuleError, NotFoundError) as exc:
        resultado = ResultadoEnvio(enviado=False, widgets=0, error=exc.detail, fecha=calendario.ahora())
    except Exception as exc:  # noqa: BLE001 — un envío roto no debe tumbar al programador
        log.exception("Error al enviar el reporte programado %s", e.id_envio)
        resultado = ResultadoEnvio(enviado=False, widgets=0, error=f"Error inesperado: {exc.__class__.__name__}", fecha=calendario.ahora())
    await db.execute(
        update(EnvioReporte).where(EnvioReporte.id_envio == e.id_envio)
        .values(ultimo_envio=resultado.fecha, ultimo_error=resultado.error)
    )
    await db.commit()
    return resultado


async def enviar_programado_ahora(db: AsyncSession, actor: Actor, id_envio: int) -> ResultadoEnvio:
    """Lo envía ya, sin mover su próxima fecha programada."""
    return await _ejecutar(db, await _envio(db, actor, id_envio))


async def ejecutar_pendientes(db: AsyncSession) -> ResultadoEjecucion:
    ahora = datetime.now(UTC)
    vencidos = list(await db.scalars(
        select(EnvioReporte).where(EnvioReporte.activo.is_(True), EnvioReporte.proximo_envio <= ahora).order_by(EnvioReporte.proximo_envio)
    ))
    enviados = fallidos = 0
    for e in vencidos:
        # Reclamarlo: solo quien logra mover su próxima fecha lo envía.
        reclamado = await db.execute(
            update(EnvioReporte)
            .where(EnvioReporte.id_envio == e.id_envio, EnvioReporte.proximo_envio == e.proximo_envio)
            .values(proximo_envio=siguiente(e, ahora))
        )
        await db.commit()
        if reclamado.rowcount != 1:
            continue
        resultado = await _ejecutar(db, e)
        enviados += resultado.enviado
        fallidos += not resultado.enviado
    return ResultadoEjecucion(revisados=len(vencidos), enviados=enviados, fallidos=fallidos)


async def programador() -> None:
    """Revisa los envíos cada minuto, mientras viva la API (ver ENVIOS_PROGRAMADOR)."""
    while True:
        try:
            async with AsyncSessionLocal() as db:
                r = await ejecutar_pendientes(db)
                if r.revisados:
                    log.info("Envíos programados: %s enviados, %s con error", r.enviados, r.fallidos)
        except Exception:  # noqa: BLE001
            log.exception("Falló la revisión de envíos programados")
        await asyncio.sleep(60 - datetime.now().second)
