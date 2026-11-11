"""Documentos de proyectos, de sus tareas y de sus entregables, guardados en Cloud Storage.

- Subir: (1) `crear_subida` valida permiso, tipo y tamaño, crea el documento `Pendiente` y entrega una URL firmada;
  (2) el navegador hace el PUT directo al bucket; (3) `confirmar` revisa que el objeto llegó con el tamaño declarado
  y lo deja `Activo`. Los pendientes de más de un día se limpian solos.
- Ver y descargar: quien ve el proyecto (ver visibilidad). La descarga es una URL firmada de pocos minutos; solo PDF
  e imágenes se abren en el navegador, lo demás se descarga (un HTML subido nunca se ejecuta en la página).
- Subir: quien gestiona el proyecto y, en una tarea (o un entregable de una tarea), la persona asignada. Una nueva
  versión, además, quien subió el documento. Eliminar: quien lo subió o quien gestiona el proyecto; se eliminan todas
  sus versiones y queda el rastro en la tabla y en la bitácora.
- En un proyecto cerrado (Completado o Cancelado) los documentos son de solo lectura. Las tareas de operación
  (sin proyecto) no llevan documentos.
- Adjuntos de una solicitud (`id_solicitud`): los ve quien ve la solicitud; los suben el solicitante mientras puede
  editarla y los evaluadores mientras no se resuelve. Al aprobarla pasan al proyecto (desde ahí siguen sus reglas) y
  la solicitud los sigue mostrando.
- En el bucket: `proyectos/{id_proyecto}/{uuid}` o `solicitudes/{id_solicitud}/{uuid}`; el nombre original solo vive
  en la base y se aplica al descargar.
"""
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.demanda import SolicitudDemanda
from app.models.documento import Documento
from app.models.enums import EstadoDocumento, EstadoProyecto
from app.models.operacion import HitoEntregable, Tarea
from app.models.proyecto import Proyecto
from app.schemas.documento import DocumentoConfig, DocumentoRead, EnlaceRead, SubidaIn, SubidaRead
from app.services import almacenamiento, auditoria_service, calendario, demanda_service, visibilidad

log = logging.getLogger(__name__)

# Extensión → tipo MIME con el que se guarda y se sirve (no se confía en el que declare el navegador).
TIPOS: dict[str, str] = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "rtf": "application/rtf",
    "txt": "text/plain",
    "csv": "text/csv",
    "md": "text/markdown",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "zip": "application/zip",
    "7z": "application/x-7z-compressed",
    "msg": "application/vnd.ms-outlook",
    "eml": "message/rfc822",
    "vsdx": "application/vnd.ms-visio.drawing",
    "mpp": "application/vnd.ms-project",
}
EN_LINEA = frozenset({
    "application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain", "text/csv", "text/markdown",
})
VIGENCIA_PENDIENTE = timedelta(days=1)
MSG_SUBIR = "Solo quien gestiona el proyecto o la persona asignada a la tarea pueden subir documentos"
MSG_ELIMINAR = "Solo quien subió el documento o quien gestiona el proyecto pueden eliminarlo"
MSG_ADJUNTAR = "La solicitud ya se resolvió o está en análisis: sus adjuntos los agregan los evaluadores"


def max_bytes() -> int:
    return settings.DOCUMENTOS_MAX_MB * 1024 * 1024


def configuracion() -> DocumentoConfig:
    return DocumentoConfig(habilitado=almacenamiento.habilitado(), max_bytes=max_bytes(), extensiones=sorted(TIPOS))


def _extension(nombre: str) -> str:
    return nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""


def _nombre_limpio(nombre: str) -> str:
    """Sin rutas ni caracteres de control: solo el nombre que se mostrará y se usará al descargar."""
    base = nombre.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in base if c.isprintable()).strip()[:255]


def _gestiona_o_asignado(actor: Actor, proyecto: Proyecto, tarea: Tarea | None) -> bool:
    return actor.gestiona_proyecto(proyecto) or (
        tarea is not None and actor.id_usuario is not None and actor.id_usuario == tarea.id_usuario
    )


def _abierto(proyecto: Proyecto) -> None:
    if EstadoProyecto(proyecto.estado_proyecto) in ESTADOS_FINALES:
        raise BusinessRuleError(f"El proyecto está '{proyecto.estado_proyecto}': sus documentos son de solo lectura")


async def _documento(db: AsyncSession, actor: Actor, id_documento: int) -> Documento:
    """El documento si quien consulta ve su proyecto o, si vino de una solicitud, la solicitud."""
    doc = await db.get(Documento, id_documento)
    if doc is None or doc.estado == EstadoDocumento.ELIMINADO.value:
        raise NotFoundError(f"Documento con id {id_documento} no existe")
    if doc.id_solicitud is not None:
        try:
            await demanda_service.obtener(db, actor, doc.id_solicitud)
            return doc
        except NotFoundError:
            if doc.id_proyecto is None:
                raise NotFoundError(f"Documento con id {id_documento} no existe") from None
    await visibilidad.exigir_proyecto(db, actor, doc.id_proyecto)
    return doc


async def _ambito(db: AsyncSession, data: SubidaIn) -> tuple[Proyecto, Tarea | None, HitoEntregable | None]:
    """Proyecto, tarea y entregable de una subida nueva; la tarea y el entregable deben ser del proyecto."""
    tarea = hito = None
    id_proyecto = data.id_proyecto
    if data.id_hito is not None:
        hito = await db.get(HitoEntregable, data.id_hito)
        if hito is None:
            raise NotFoundError(f"Entregable con id {data.id_hito} no existe")
        id_proyecto = id_proyecto or hito.id_proyecto
        if hito.id_proyecto != id_proyecto:
            raise BusinessRuleError("El entregable no es de ese proyecto")
    id_tarea = data.id_tarea or (hito.id_tarea if hito else None)
    if id_tarea is not None:
        tarea = await db.get(Tarea, id_tarea)
        if tarea is None:
            raise NotFoundError(f"Tarea con id {id_tarea} no existe")
        if tarea.id_proyecto is None:
            raise BusinessRuleError("Las tareas de operación no llevan documentos")
        id_proyecto = id_proyecto or tarea.id_proyecto
        if tarea.id_proyecto != id_proyecto:
            raise BusinessRuleError("La tarea no es de ese proyecto")
    if id_proyecto is None:
        raise BusinessRuleError("Indica el proyecto, la tarea o el entregable del documento")
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    return proyecto, tarea, hito


async def _limpiar_pendientes(db: AsyncSession) -> None:
    """Subidas que nunca se confirmaron: fuera de la base y del bucket."""
    viejos = list(await db.scalars(select(Documento).where(
        Documento.estado == EstadoDocumento.PENDIENTE.value,
        Documento.fecha_subida < calendario.ahora() - VIGENCIA_PENDIENTE,
    )))
    if not viejos:
        return
    try:
        await almacenamiento.borrar(*(d.ruta_objeto for d in viejos))
    except Exception:  # noqa: BLE001 — se reintenta en la próxima limpieza
        log.warning("No se pudieron borrar %d subidas pendientes del bucket", len(viejos), exc_info=True)
        return
    for d in viejos:
        await db.delete(d)


async def _leer(db: AsyncSession, actor: Actor, docs: list[Documento], versiones: dict[int, int] | None = None) -> list[DocumentoRead]:
    if not docs:
        return []
    ids_tareas = {d.id_tarea for d in docs if d.id_tarea}
    ids_hitos = {d.id_hito for d in docs if d.id_hito}
    tareas = dict((await db.execute(select(Tarea.id_tarea, Tarea.titulo).where(Tarea.id_tarea.in_(ids_tareas)))).all()) if ids_tareas else {}
    hitos = dict((await db.execute(
        select(HitoEntregable.id_hito, HitoEntregable.nombre_entregable).where(HitoEntregable.id_hito.in_(ids_hitos))
    )).all()) if ids_hitos else {}
    proyectos = {p.id_proyecto: p for p in await db.scalars(select(Proyecto).where(Proyecto.id_proyecto.in_({d.id_proyecto for d in docs})))}
    solicitudes = {s.id_solicitud: s for s in await db.scalars(
        select(SolicitudDemanda).where(SolicitudDemanda.id_solicitud.in_({d.id_solicitud for d in docs if d.id_proyecto is None}))
    )}
    primeros = await _primeros(db, {d.id_grupo for d in docs})
    salida = []
    for d in docs:
        autor = primeros.get(d.id_grupo, d.id_subido_por)
        es_autor = actor.id_usuario is not None and actor.id_usuario == autor
        if d.id_proyecto is None:
            s = solicitudes[d.id_solicitud]
            puede = s.estado_demanda not in demanda_service.RESUELTAS and (actor.gestiona_equipo or es_autor)
        else:
            p = proyectos[d.id_proyecto]
            puede = EstadoProyecto(p.estado_proyecto) not in ESTADOS_FINALES and (actor.gestiona_proyecto(p) or es_autor)
        salida.append(DocumentoRead.model_validate(d).model_copy(update={
            "titulo_tarea": tareas.get(d.id_tarea), "nombre_hito": hitos.get(d.id_hito),
            "versiones": (versiones or {}).get(d.id_grupo, 1), "puede_eliminar": puede,
        }))
    return salida


async def _primeros(db: AsyncSession, grupos: set[int]) -> dict[int, int | None]:
    """Quién subió la primera versión de cada documento (es su dueño para eliminarlo)."""
    return dict((await db.execute(
        select(Documento.id_documento, Documento.id_subido_por).where(Documento.id_documento.in_(grupos))
    )).all())


async def listar(
    db: AsyncSession, actor: Actor, id_proyecto: int, *, id_tarea: int | None = None, id_hito: int | None = None,
) -> list[DocumentoRead]:
    """La última versión de cada documento activo, los más recientes primero. Un conjunto, con sus subproyectos."""
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    # Un conjunto muestra también los de sus subproyectos (ahí viven las tareas de cada departamento).
    ids = [id_proyecto, *await db.scalars(select(Proyecto.id_proyecto).where(Proyecto.id_proyecto_padre == id_proyecto))]
    stmt = select(Documento).where(Documento.id_proyecto.in_(ids), Documento.estado == EstadoDocumento.ACTIVO.value)
    if id_tarea is not None:
        stmt = stmt.where(Documento.id_tarea == id_tarea)
    if id_hito is not None:
        stmt = stmt.where(Documento.id_hito == id_hito)
    ultimas: dict[int, Documento] = {}
    versiones: dict[int, int] = {}
    for d in await db.scalars(stmt.order_by(Documento.version)):
        ultimas[d.id_grupo] = d
        versiones[d.id_grupo] = versiones.get(d.id_grupo, 0) + 1
    docs = sorted(ultimas.values(), key=lambda d: d.fecha_subida, reverse=True)
    return await _leer(db, actor, docs, versiones)


async def listar_solicitud(db: AsyncSession, actor: Actor, id_solicitud: int) -> list[DocumentoRead]:
    """Adjuntos de la solicitud (última versión de cada uno), también después de pasar al proyecto."""
    await demanda_service.obtener(db, actor, id_solicitud)
    stmt = select(Documento).where(Documento.id_solicitud == id_solicitud, Documento.estado == EstadoDocumento.ACTIVO.value)
    ultimas: dict[int, Documento] = {}
    versiones: dict[int, int] = {}
    for d in await db.scalars(stmt.order_by(Documento.version)):
        ultimas[d.id_grupo] = d
        versiones[d.id_grupo] = versiones.get(d.id_grupo, 0) + 1
    docs = sorted(ultimas.values(), key=lambda d: d.fecha_subida, reverse=True)
    return await _leer(db, actor, docs, versiones)


async def _subida_solicitud(db: AsyncSession, actor: Actor, id_solicitud: int, anterior: Documento | None) -> SolicitudDemanda:
    s = await demanda_service.obtener(db, actor, id_solicitud)
    autor = (await _primeros(db, {anterior.id_grupo})).get(anterior.id_grupo) if anterior else None
    exigir(demanda_service.admite_adjuntos(actor, s) or (
        anterior is not None and s.estado_demanda not in demanda_service.RESUELTAS and actor.id_usuario == autor
    ), MSG_ADJUNTAR)
    return s


async def versiones(db: AsyncSession, actor: Actor, id_documento: int) -> list[DocumentoRead]:
    """Todas las versiones activas del documento, de la más reciente a la primera."""
    doc = await _documento(db, actor, id_documento)
    docs = list(await db.scalars(
        select(Documento).where(Documento.id_grupo == doc.id_grupo, Documento.estado == EstadoDocumento.ACTIVO.value)
        .order_by(Documento.version.desc())
    ))
    return await _leer(db, actor, docs)


async def crear_subida(db: AsyncSession, actor: Actor, data: SubidaIn) -> SubidaRead:
    if not almacenamiento.habilitado():
        raise BusinessRuleError("Los documentos no están configurados en este ambiente")
    nombre = _nombre_limpio(data.nombre)
    content_type = TIPOS.get(_extension(nombre))
    if not nombre or content_type is None:
        raise BusinessRuleError(f"Tipo de archivo no permitido. Se aceptan: {', '.join(sorted(TIPOS))}")
    if data.tamano_bytes > max_bytes():
        raise BusinessRuleError(f"El archivo pesa más de {settings.DOCUMENTOS_MAX_MB} MB")

    anterior = solicitud = proyecto = tarea = id_hito = None
    if data.id_documento_anterior is not None:
        anterior = await _documento(db, actor, data.id_documento_anterior)
        if anterior.estado != EstadoDocumento.ACTIVO.value:
            raise BusinessRuleError("Solo se agregan versiones a un documento ya subido")
    if anterior is not None and anterior.id_proyecto is None:
        solicitud = await _subida_solicitud(db, actor, anterior.id_solicitud, anterior)
    elif anterior is None and data.id_solicitud is not None:
        solicitud = await _subida_solicitud(db, actor, data.id_solicitud, None)
    elif anterior is not None:
        proyecto = await db.get(Proyecto, anterior.id_proyecto)
        tarea = await db.get(Tarea, anterior.id_tarea) if anterior.id_tarea else None
        id_hito = anterior.id_hito
        autor = (await _primeros(db, {anterior.id_grupo})).get(anterior.id_grupo)
        exigir(
            _gestiona_o_asignado(actor, proyecto, tarea) or (actor.id_usuario is not None and actor.id_usuario == autor),
            MSG_SUBIR,
        )
    else:
        proyecto, tarea, hito = await _ambito(db, data)
        await visibilidad.exigir_proyecto(db, actor, proyecto.id_proyecto)
        id_hito = hito.id_hito if hito else None
        exigir(_gestiona_o_asignado(actor, proyecto, tarea), MSG_SUBIR)
    if proyecto is not None:
        _abierto(proyecto)

    await _limpiar_pendientes(db)
    version = 1
    if anterior is not None:
        version = 1 + max(await db.scalars(select(Documento.version).where(Documento.id_grupo == anterior.id_grupo)))
    doc = Documento(
        id_grupo=anterior.id_grupo if anterior else None, version=version,
        id_proyecto=proyecto.id_proyecto if proyecto else None, id_solicitud=solicitud.id_solicitud if solicitud else None,
        id_tarea=tarea.id_tarea if tarea else None, id_hito=id_hito, nombre=nombre,
        descripcion=(data.descripcion or "").strip() or (anterior.descripcion if anterior else None),
        content_type=content_type, tamano_bytes=data.tamano_bytes,
        ruta_objeto=f"proyectos/{proyecto.id_proyecto}/{uuid.uuid4()}" if proyecto else f"solicitudes/{solicitud.id_solicitud}/{uuid.uuid4()}",
        estado=EstadoDocumento.PENDIENTE.value,
        id_subido_por=actor.id_usuario, subido_por_nombre=actor.nombre,
    )
    db.add(doc)
    await db.flush()
    if doc.id_grupo is None:
        doc.id_grupo = doc.id_documento
    url, encabezados = await almacenamiento.url_subida(doc.ruta_objeto, content_type, data.tamano_bytes)
    await db.commit()
    await db.refresh(doc)
    return SubidaRead(
        documento=(await _leer(db, actor, [doc]))[0], url=url, encabezados=encabezados,
        expira=calendario.ahora() + almacenamiento.VIGENCIA_SUBIDA,
    )


async def confirmar(db: AsyncSession, actor: Actor, id_documento: int) -> DocumentoRead:
    doc = await _documento(db, actor, id_documento)
    if doc.estado == EstadoDocumento.ACTIVO.value:
        return (await _leer(db, actor, [doc]))[0]
    exigir(actor.id_usuario == doc.id_subido_por, "Solo quien inició la subida puede confirmarla")
    tamano = await almacenamiento.tamano(doc.ruta_objeto)
    if tamano is None:
        raise BusinessRuleError("El archivo aún no llega al almacenamiento; vuelve a subirlo")
    if tamano != doc.tamano_bytes:
        await almacenamiento.borrar(doc.ruta_objeto)
        raise BusinessRuleError("El archivo no llegó completo; vuelve a subirlo")
    doc.estado = EstadoDocumento.ACTIVO.value
    doc.fecha_subida = calendario.ahora()
    resumen = f"Subió el documento «{doc.nombre}»" if doc.version == 1 else f"Subió la versión {doc.version} de «{doc.nombre}»"
    auditoria_service.registrar(
        db, actor, entidad="documento", id_entidad=doc.id_grupo, id_proyecto=doc.id_proyecto, accion="alta",
        resumen=resumen + (f" (tarea {doc.id_tarea})" if doc.id_tarea else ""),
    )
    await db.commit()
    await db.refresh(doc)
    return (await _leer(db, actor, [doc]))[0]


async def enlace(db: AsyncSession, actor: Actor, id_documento: int, en_linea: bool = False) -> EnlaceRead:
    doc = await _documento(db, actor, id_documento)
    if doc.estado != EstadoDocumento.ACTIVO.value:
        raise NotFoundError(f"Documento con id {id_documento} no existe")
    url = await almacenamiento.url_descarga(
        doc.ruta_objeto, doc.nombre, doc.content_type, en_linea=en_linea and doc.content_type in EN_LINEA,
    )
    return EnlaceRead(url=url, expira=calendario.ahora() + almacenamiento.VIGENCIA_DESCARGA)


async def eliminar(db: AsyncSession, actor: Actor, id_documento: int) -> None:
    """Elimina el documento con todas sus versiones."""
    doc = await _documento(db, actor, id_documento)
    autor = (await _primeros(db, {doc.id_grupo})).get(doc.id_grupo)
    es_autor = actor.id_usuario is not None and actor.id_usuario == autor
    if doc.id_proyecto is None:
        s = await db.get(SolicitudDemanda, doc.id_solicitud)
        exigir(actor.gestiona_equipo or es_autor, MSG_ELIMINAR)
        if s.estado_demanda in demanda_service.RESUELTAS:
            raise BusinessRuleError("La solicitud ya se resolvió: sus adjuntos son de solo lectura")
    else:
        proyecto = await db.get(Proyecto, doc.id_proyecto)
        exigir(actor.gestiona_proyecto(proyecto) or es_autor, MSG_ELIMINAR)
        _abierto(proyecto)
    grupo = list(await db.scalars(
        select(Documento).where(Documento.id_grupo == doc.id_grupo, Documento.estado != EstadoDocumento.ELIMINADO.value)
    ))
    activas = sum(1 for d in grupo if d.estado == EstadoDocumento.ACTIVO.value)
    ahora = calendario.ahora()
    for d in grupo:
        d.estado, d.fecha_eliminacion = EstadoDocumento.ELIMINADO.value, ahora
        d.id_eliminado_por, d.eliminado_por_nombre = actor.id_usuario, actor.nombre
    auditoria_service.registrar(
        db, actor, entidad="documento", id_entidad=doc.id_grupo, id_proyecto=doc.id_proyecto, accion="baja",
        resumen=f"Eliminó el documento «{doc.nombre}»" + (f" con sus {activas} versiones" if activas > 1 else ""),
    )
    await db.commit()
    # El bucket conserva lo borrado durante su periodo de borrado suave.
    try:
        await almacenamiento.borrar(*(d.ruta_objeto for d in grupo))
    except Exception:  # noqa: BLE001 — el documento ya no se ve; el objeto queda huérfano en el bucket
        log.warning("No se pudieron borrar del bucket las versiones del documento %s", doc.id_grupo, exc_info=True)


async def borrar_de_proyectos(ids_proyectos: list[int]) -> None:
    """Tras eliminar proyectos de forma definitiva: sus archivos fuera del bucket."""
    for id_proyecto in ids_proyectos:
        try:
            await almacenamiento.borrar_prefijo(f"proyectos/{id_proyecto}/")
        except Exception:  # noqa: BLE001
            log.warning("No se pudieron borrar del bucket los documentos del proyecto %s", id_proyecto, exc_info=True)
