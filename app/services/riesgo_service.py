"""Registro de riesgos del proyecto.

Severidad = probabilidad × impacto (1–25): ≥ 15 Alto, ≥ 8 Medio, si no Bajo. Los gestiona quien gestiona el proyecto
(un conjunto lista también los de sus subproyectos). Materializar un riesgo registra un bloqueo (de una tarea o de la
etapa actual del proyecto) y los deja ligados; cerrar uno abierto lo da por superado.
"""
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.control import Riesgo
from app.models.enums import EstadoProyecto, EstadoRiesgo
from app.models.operacion import EtapaProyecto, Tarea
from app.models.organizacion import Usuario
from app.models.proyecto import Proyecto
from app.schemas.bloqueo import BloqueoCreate
from app.schemas.control import MaterializarIn, RiesgoIn, RiesgoRead, RiesgoUpdate
from app.services import auditoria_service, bloqueo_service, calendario, conjunto_service, finanzas_service, visibilidad

MSG_GESTION = "Solo el líder del proyecto, el Gerente de su departamento o el Administrador gestionan sus riesgos"


def nivel(severidad: int) -> str:
    return "Alto" if severidad >= 15 else "Medio" if severidad >= 8 else "Bajo"


def _leer(r: Riesgo, hoy: date) -> RiesgoRead:
    severidad = r.probabilidad * r.impacto
    return RiesgoRead(
        id_riesgo=r.id_riesgo, id_proyecto=r.id_proyecto, titulo=r.titulo, descripcion=r.descripcion, categoria=r.categoria,
        probabilidad=r.probabilidad, impacto=r.impacto, severidad=severidad, nivel=nivel(severidad), estrategia=r.estrategia,
        plan_respuesta=r.plan_respuesta, id_responsable=r.id_responsable, fecha_revision=r.fecha_revision,
        revision_vencida=r.estado == EstadoRiesgo.ABIERTO.value and r.fecha_revision is not None and r.fecha_revision < hoy,
        estado=r.estado, id_bloqueo=r.id_bloqueo, fecha_creacion=r.fecha_creacion, fecha_cierre=r.fecha_cierre,
    )


async def _proyecto(db: AsyncSession, actor: Actor, id_proyecto: int, *, gestion: bool = False) -> Proyecto:
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    if gestion:
        exigir(actor.gestiona_proyecto(proyecto), MSG_GESTION)
        if EstadoProyecto(proyecto.estado_proyecto) in ESTADOS_FINALES:
            raise BusinessRuleError(f"El proyecto está '{proyecto.estado_proyecto}': sus riesgos ya no admiten cambios")
    return proyecto


async def _riesgo(db: AsyncSession, id_proyecto: int, id_riesgo: int) -> Riesgo:
    r = await db.get(Riesgo, id_riesgo)
    if r is None or r.id_proyecto != id_proyecto:
        raise NotFoundError(f"El riesgo {id_riesgo} no existe en el proyecto {id_proyecto}")
    return r


async def _validar_responsable(db: AsyncSession, id_usuario: int | None) -> None:
    if id_usuario is not None:
        u = await db.get(Usuario, id_usuario)
        if u is None or not u.activo:
            raise BusinessRuleError(f"Usuario con id {id_usuario} no existe o está inactivo")


async def listar(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[RiesgoRead]:
    proyecto = await _proyecto(db, actor, id_proyecto)
    ids = await finanzas_service.alcance(db, proyecto)
    hoy = calendario.hoy()
    filas = await db.scalars(select(Riesgo).where(Riesgo.id_proyecto.in_(ids)))
    leidos = [_leer(r, hoy) for r in filas]
    orden = {EstadoRiesgo.ABIERTO.value: 0, EstadoRiesgo.MATERIALIZADO.value: 1, EstadoRiesgo.CERRADO.value: 2}
    return sorted(leidos, key=lambda r: (orden[r.estado], -r.severidad, r.titulo))


async def crear(db: AsyncSession, actor: Actor, id_proyecto: int, data: RiesgoIn) -> RiesgoRead:
    await _proyecto(db, actor, id_proyecto, gestion=True)
    await _validar_responsable(db, data.id_responsable)
    r = Riesgo(id_proyecto=id_proyecto, **{k: (v.value if hasattr(v, "value") else v) for k, v in data.model_dump().items()})
    db.add(r)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion",
                                resumen=f"Registró el riesgo «{data.titulo}» (P{data.probabilidad}×I{data.impacto})")
    await db.commit()
    await db.refresh(r)
    return _leer(r, calendario.hoy())


async def actualizar(db: AsyncSession, actor: Actor, id_proyecto: int, id_riesgo: int, data: RiesgoUpdate) -> RiesgoRead:
    await _proyecto(db, actor, id_proyecto, gestion=True)
    r = await _riesgo(db, id_proyecto, id_riesgo)
    cambios = data.model_dump(exclude_unset=True)
    if "id_responsable" in cambios:
        await _validar_responsable(db, cambios["id_responsable"])
    for campo in ("titulo", "categoria", "probabilidad", "impacto", "estrategia", "estado"):
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")
    if "estado" in cambios:
        if r.estado == EstadoRiesgo.MATERIALIZADO.value and cambios["estado"] == EstadoRiesgo.ABIERTO.value:
            raise BusinessRuleError("Un riesgo materializado ya es una pausa: gestiónala desde ahí")
        r.fecha_cierre = calendario.hoy() if cambios["estado"] == EstadoRiesgo.CERRADO.value else None
    antes = {c: getattr(r, c) for c in cambios}
    for campo, valor in cambios.items():
        setattr(r, campo, valor.value if hasattr(valor, "value") else valor)
    diff = auditoria_service.diferencias(antes, {c: getattr(r, c) for c in cambios})
    if diff:
        auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion", cambios=diff,
                                    resumen=f"Editó el riesgo «{r.titulo}»: {', '.join(diff)}")
    await db.commit()
    return _leer(r, calendario.hoy())


async def eliminar(db: AsyncSession, actor: Actor, id_proyecto: int, id_riesgo: int) -> None:
    await _proyecto(db, actor, id_proyecto, gestion=True)
    r = await _riesgo(db, id_proyecto, id_riesgo)
    auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="baja",
                                resumen=f"Eliminó el riesgo «{r.titulo}»")
    await db.delete(r)
    await db.commit()


async def materializar(db: AsyncSession, actor: Actor, id_proyecto: int, id_riesgo: int, data: MaterializarIn) -> RiesgoRead:
    proyecto = await _proyecto(db, actor, id_proyecto, gestion=True)
    r = await _riesgo(db, id_proyecto, id_riesgo)
    if r.estado != EstadoRiesgo.ABIERTO.value:
        raise BusinessRuleError(f"El riesgo ya está '{r.estado}'")
    descripcion = data.descripcion or f"Se materializó el riesgo «{r.titulo}»"
    if data.id_tarea is not None:
        tarea = await db.get(Tarea, data.id_tarea)
        familia = await conjunto_service.ids_familia(db, proyecto)
        if tarea is None or tarea.id_proyecto not in familia:
            raise BusinessRuleError(f"La tarea {data.id_tarea} no es de este proyecto")
        alta = BloqueoCreate(id_tarea=data.id_tarea, causa_raiz=data.causa_raiz, responsable_origen=data.responsable_origen,
                             descripcion=descripcion)
    else:
        if proyecto.es_conjunto:
            raise BusinessRuleError("En un proyecto conjunto indica la tarea que se pausa")
        etapa = await db.scalar(select(EtapaProyecto).where(
            EtapaProyecto.id_proyecto == id_proyecto, EtapaProyecto.nombre_etapa == proyecto.etapa_actual
        ))
        if etapa is None:
            raise BusinessRuleError("El proyecto no tiene etapa actual: indica la tarea que se pausa")
        alta = BloqueoCreate(id_proyecto=id_proyecto, id_etapa=etapa.id_etapa, causa_raiz=data.causa_raiz,
                             responsable_origen=data.responsable_origen, descripcion=descripcion)
    bloqueo = await bloqueo_service.registrar_bloqueo(db, actor, alta)
    r = await _riesgo(db, id_proyecto, id_riesgo)
    r.estado, r.id_bloqueo, r.fecha_cierre = EstadoRiesgo.MATERIALIZADO.value, bloqueo.id_bloqueo, calendario.hoy()
    await db.commit()
    return _leer(r, calendario.hoy())
