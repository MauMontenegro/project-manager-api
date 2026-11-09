"""Soportes: eventos que no se pueden planear (un incidente, una solicitud al momento) y que se registran cuando
ocurren, con las horas que tomaron.

Se asocian a la empresa atendida (catálogo) y, opcional, a una de sus áreas. Son tareas de operación como las recurrentes (sin proyecto ni etapa; ver tarea_service para editarlos) y pertenecen a
quien los atendió: la persona registra los suyos; el Gerente de su departamento o el Administrador también pueden.
Las horas se asientan en el registro de horas del día en que ocurrió. Resuelto queda `Finalizado` ese día; si sigue en
atención, queda `En progreso` y se le siguen registrando horas como a cualquier tarea.
"""
from datetime import datetime, time
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.control import RegistroHoras
from app.models.enums import EstadoTarea
from app.models.operacion import Tarea
from app.models.organizacion import Empresa, Usuario
from app.schemas.tarea import SoporteCreate, TareaRead
from app.services import auditoria_service, calendario, recurrente_service, tarea_service

MSG_GESTION = "Solo la persona, el Gerente de su departamento o el Administrador registran sus soportes"
MAX_DIA = Decimal(24)


async def crear(db: AsyncSession, actor: Actor, data: SoporteCreate) -> TareaRead:
    id_usuario = data.id_usuario or actor.id_usuario
    persona = await db.get(Usuario, id_usuario) if id_usuario else None
    if persona is None or not persona.activo:
        raise NotFoundError(f"Usuario con id {id_usuario} no existe o está inactivo")
    exigir(recurrente_service.gestiona_persona(actor, persona), MSG_GESTION)
    hoy = calendario.hoy()
    if data.fecha > hoy:
        raise BusinessRuleError("Un soporte se registra cuando ya ocurrió: la fecha no puede ser futura")
    await tarea_service.validar_empresa_area(db, data.id_empresa, data.id_area)
    ocupadas = await db.scalar(
        select(func.coalesce(func.sum(RegistroHoras.horas), 0))
        .where(RegistroHoras.id_usuario == persona.id_usuario, RegistroHoras.fecha == data.fecha)
    ) or Decimal(0)
    if ocupadas + data.horas > MAX_DIA:
        raise BusinessRuleError(
            f"{persona.nombre} ya tiene {Decimal(ocupadas).normalize():f} h registradas ese día: no caben {data.horas.normalize():f} h más"
        )

    resuelto = data.resuelto
    tarea = Tarea(
        soporte=True, titulo=data.titulo.strip(), descripcion=data.descripcion, id_usuario=persona.id_usuario,
        id_empresa=data.id_empresa, id_area=data.id_area,
        horas_asignadas=data.horas, horas_reales=data.horas, fecha_inicio=data.fecha,
        # Si sigue abierto, su fecha límite es hoy: lo que falta se ve como pendiente del día.
        fecha_fin=data.fecha if resuelto else hoy,
        estado=(EstadoTarea.FINALIZADO if resuelto else EstadoTarea.EN_PROGRESO).value,
        fecha_finalizacion=(calendario.ahora() if data.fecha == hoy else datetime.combine(data.fecha, time(18), calendario.zona()))
        if resuelto else None,
    )
    db.add(tarea)
    await db.flush()
    db.add(RegistroHoras(
        id_tarea=tarea.id_tarea, id_usuario=persona.id_usuario, fecha=data.fecha, horas=data.horas, nota="Registradas con el soporte",
    ))
    auditoria_service.registrar(
        db, actor, entidad="tarea", id_entidad=tarea.id_tarea, id_usuario_afectado=persona.id_usuario, accion="alta",
        resumen=f"Registró el soporte · lo atendió {persona.nombre} · {data.horas.normalize():f} h"
        + f" · {(await db.get(Empresa, data.id_empresa)).nombre_empresa}" + (" · resuelto" if resuelto else " · sigue en atención"),
    )
    await db.commit()
    return await tarea_service.obtener_tarea(db, actor, tarea.id_tarea)
