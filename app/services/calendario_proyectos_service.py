"""Fechas relevantes de un conjunto de proyectos para el calendario del portafolio, por capas:

- hito: entrega real o, si no hay, fecha comprometida; vencido si ya pasó y no se ha entregado ni aprobado.
- etapa: fin estimado de cada etapa (el cambio de fase); vencida si pasó y no se completó.
- tarea: vencimiento (fin) de las tareas abiertas; vencida si ya pasó.
- bloqueo: fecha compromiso de desbloqueo de los bloqueos abiertos.
- pago: pago a proveedor (pagado o programado); el monto solo para quien ve costos.
- ausencia: ausencias de las personas con tareas en esos proyectos que se cruzan con el rango.
- riesgo: próxima revisión de los riesgos no cerrados.

Con `atrasados`, además de lo del rango llega todo lo abierto cuya fecha ya pasó (sin importar cuándo): la app lo junta
en «hoy» para que lo vencido de meses anteriores no se pierda de vista. Las ausencias nunca están atrasadas.
"""
from collections.abc import Iterable
from datetime import date

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Actor
from app.models.control import Riesgo
from app.models.enums import EstadoHito, EstadoProyecto, EstadoRiesgo, EstadoTarea
from app.models.equipo import Ausencia
from app.models.operacion import BloqueoInterrupcion, EtapaProyecto, HitoEntregable, Tarea
from app.models.organizacion import Usuario
from app.models.proveedor import ContratoProveedor, PagoProveedor, Proveedor
from app.schemas.calendario_proyectos import CapaCalendario, EventoCalendario
from app.services import calendario

ETAPA_CERRADA = (EstadoProyecto.COMPLETADO.value, EstadoProyecto.CANCELADO.value)
HITO_CUMPLIDO = (EstadoHito.ENTREGADO.value, EstadoHito.APROBADO.value)


async def eventos(
    db: AsyncSession, actor: Actor, ids: list[int], desde: date, hasta: date, capas: Iterable[CapaCalendario],
    atrasados: bool = False,
) -> list[EventoCalendario]:
    """Eventos de `capas` entre `desde` y `hasta` (inclusive) de los proyectos `ids`, ya acotados a los visibles; con
    `atrasados`, también los abiertos con fecha vencida fuera del rango."""
    capas = set(capas)
    hoy = calendario.hoy()
    salida: list[EventoCalendario] = []
    if not ids:
        return salida

    def cuando(fecha, vencido):
        """En el rango o, si se piden los atrasados, vencido (fecha pasada y sin cumplir) en cualquier fecha."""
        return or_(fecha.between(desde, hasta), vencido) if atrasados else fecha.between(desde, hasta)

    if "hito" in capas:
        fecha = func.coalesce(HitoEntregable.fecha_entrega_real, HitoEntregable.fecha_comprometida)
        for h in await db.scalars(select(HitoEntregable).where(
            HitoEntregable.id_proyecto.in_(ids),
            cuando(fecha, and_(HitoEntregable.fecha_entrega_real.is_(None), HitoEntregable.estado_hito.not_in(HITO_CUMPLIDO),
                               HitoEntregable.fecha_comprometida < hoy)),
        )):
            dia = h.fecha_entrega_real or h.fecha_comprometida
            salida.append(EventoCalendario(
                capa="hito", id=h.id_hito, id_proyecto=h.id_proyecto, titulo=h.nombre_entregable, desde=dia, hasta=dia,
                estado=h.estado_hito, detalle=h.tipo,
                vencido=h.fecha_entrega_real is None and h.estado_hito not in HITO_CUMPLIDO and dia < hoy,
            ))

    if "etapa" in capas:
        for e in await db.scalars(select(EtapaProyecto).where(
            EtapaProyecto.id_proyecto.in_(ids),
            cuando(EtapaProyecto.fecha_fin_est, and_(EtapaProyecto.estado_etapa.not_in(ETAPA_CERRADA), EtapaProyecto.fecha_fin_est < hoy)),
        )):
            salida.append(EventoCalendario(
                capa="etapa", id=e.id_etapa, id_proyecto=e.id_proyecto, titulo=e.nombre_etapa,
                desde=e.fecha_fin_est, hasta=e.fecha_fin_est, estado=e.estado_etapa,
                vencido=e.estado_etapa not in ETAPA_CERRADA and e.fecha_fin_est < hoy,
            ))

    if "tarea" in capas:
        for t, nombre in await db.execute(
            select(Tarea, Usuario.nombre).join(Usuario, Usuario.id_usuario == Tarea.id_usuario).where(
                Tarea.id_proyecto.in_(ids), Tarea.estado != EstadoTarea.FINALIZADO.value, cuando(Tarea.fecha_fin, Tarea.fecha_fin < hoy),
            )
        ):
            salida.append(EventoCalendario(
                capa="tarea", id=t.id_tarea, id_proyecto=t.id_proyecto, titulo=t.titulo, desde=t.fecha_fin, hasta=t.fecha_fin,
                estado=t.estado, persona=nombre, vencido=t.fecha_fin < hoy,
            ))

    if "bloqueo" in capas:
        for b in await db.scalars(select(BloqueoInterrupcion).where(
            BloqueoInterrupcion.id_proyecto.in_(ids), BloqueoInterrupcion.fecha_fin_bloqueo.is_(None),
            cuando(BloqueoInterrupcion.fecha_compromiso, BloqueoInterrupcion.fecha_compromiso < hoy),
        )):
            salida.append(EventoCalendario(
                capa="bloqueo", id=b.id_bloqueo, id_proyecto=b.id_proyecto, titulo=b.causa_raiz,
                desde=b.fecha_compromiso, hasta=b.fecha_compromiso, estado="Abierto", detalle=b.descripcion,
                persona=b.responsable_resolucion, vencido=b.fecha_compromiso < hoy,
            ))

    if "pago" in capas:
        fecha = func.coalesce(PagoProveedor.fecha_pago, PagoProveedor.fecha_programada)
        for pago, id_proyecto, proveedor in await db.execute(
            select(PagoProveedor, ContratoProveedor.id_proyecto, Proveedor.nombre)
            .join(ContratoProveedor, ContratoProveedor.id_contrato == PagoProveedor.id_contrato)
            .join(Proveedor, Proveedor.id_proveedor == ContratoProveedor.id_proveedor)
            .where(ContratoProveedor.id_proyecto.in_(ids),
                   cuando(fecha, and_(PagoProveedor.fecha_pago.is_(None), PagoProveedor.fecha_programada < hoy)))
        ):
            dia = pago.fecha_pago or pago.fecha_programada
            salida.append(EventoCalendario(
                capa="pago", id=pago.id_pago, id_proyecto=id_proyecto, titulo=pago.concepto, desde=dia, hasta=dia,
                estado="Pagado" if pago.fecha_pago else "Programado", persona=proveedor,
                detalle=f"${pago.monto:,.2f}" if actor.ve_costos else None,
                vencido=pago.fecha_pago is None and dia < hoy,
            ))

    if "ausencia" in capas:
        con_tareas = select(Tarea.id_usuario).where(Tarea.id_proyecto.in_(ids)).distinct()
        for a, nombre in await db.execute(
            select(Ausencia, Usuario.nombre).join(Usuario, Usuario.id_usuario == Ausencia.id_usuario).where(
                Ausencia.id_usuario.in_(con_tareas), and_(Ausencia.fecha_inicio <= hasta, Ausencia.fecha_fin >= desde),
            )
        ):
            salida.append(EventoCalendario(
                capa="ausencia", id=a.id_ausencia, id_proyecto=None, titulo=nombre, desde=a.fecha_inicio, hasta=a.fecha_fin,
                estado=a.tipo, detalle=a.nota, persona=nombre,
            ))

    if "riesgo" in capas:
        for r, nombre in await db.execute(
            select(Riesgo, Usuario.nombre).outerjoin(Usuario, Usuario.id_usuario == Riesgo.id_responsable).where(
                Riesgo.id_proyecto.in_(ids), Riesgo.estado != EstadoRiesgo.CERRADO.value,
                cuando(Riesgo.fecha_revision, Riesgo.fecha_revision < hoy),
            )
        ):
            salida.append(EventoCalendario(
                capa="riesgo", id=r.id_riesgo, id_proyecto=r.id_proyecto, titulo=r.titulo, desde=r.fecha_revision,
                hasta=r.fecha_revision, estado=r.estado, detalle=f"Probabilidad {r.probabilidad} × impacto {r.impacto}",
                persona=nombre, vencido=r.fecha_revision < hoy,
            ))

    return sorted(salida, key=lambda e: (e.desde, e.capa, e.titulo))
