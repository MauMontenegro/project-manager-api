from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import Actor, exigir
from app.models.demanda import SolicitudDemanda
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.departamento import Etiqueta
from app.models.documento import Documento
from app.models.enums import (
    AmbitoPlantilla, DepartamentoProyecto, EstadoDemanda, EstadoProyecto, Semaforo, TipoRecurso,
)
from app.models.operacion import EtapaProyecto, Tarea
from app.models.organizacion import Area, Empresa, Usuario
from app.models.proyecto import Proyecto
from app.models.tablas_uniones import AsignacionRecurso, ProyectoEmpresaImpactada
from app.services import (
    auditoria_service, avance_service, conjunto_service, configuracion_service, demanda_service, departamento_service, desfase_service,
    documento_service,
    equipo_service, equipo_trabajo_service, historial_fechas_service, semaforo_service, tarea_service,
)
from app.schemas.equipo import AsignacionPersonaRead
from app.schemas.proyecto import (
    CAMPOS_PRODUCT_OWNER,
    AsignacionCreate,
    AsignacionRead,
    EmpresaImpactadaIn,
    EtapaUpdate,
    ProyectoCambioEstado,
    ProyectoCreate,
    ProyectoUpdate,
    SubproyectoIn,
)

MSG_GESTION = "Solo el líder del proyecto, el Gerente de su departamento o el Administrador pueden modificarlo"
# Un conjunto suma el presupuesto de sus subproyectos; sus fechas tentativa y comprometida son propias.
CAMPOS_CONSOLIDADOS = {"horas_presupuestadas"}
# Campos del proyecto que se comparan para la bitácora, con su nombre legible.
ETIQUETAS_CAMPOS = {
    "nombre_proyecto": "Nombre", "problema_oportunidad": "Problema u oportunidad", "objetivo": "Objetivo",
    "alcance": "Alcance", "fuera_de_alcance": "Fuera de alcance", "fecha_tentativa": "Fecha tentativa",
    "fecha_comprometida": "Fecha comprometida", "horas_presupuestadas": "Horas presupuestadas", "lider_id": "Líder",
    "product_owner_id": "Product Owner", "product_owner_nombre": "Product Owner (nombre)",
    "product_owner_correo": "Product Owner (correo)", "product_owner_id_area": "Área del Product Owner",
    "departamento": "Departamento", "id_equipo_trabajo": "Equipo de trabajo", "etiquetas": "Etiquetas",
    "empresas_impactadas": "Empresas impactadas",
}


async def _usuario_activo(db: AsyncSession, id_usuario: int, rol: str) -> Usuario:
    usuario = await db.get(Usuario, id_usuario)
    if usuario is None:
        raise NotFoundError(f"{rol} con id {id_usuario} no existe")
    if not usuario.activo:
        raise BusinessRuleError(f"{rol} con id {id_usuario} está inactivo")
    if rol in ("Líder", "Product Owner") and usuario.tipo_recurso == TipoRecurso.ACTIVO.value:
        raise BusinessRuleError(f"'{usuario.nombre}' es un activo: no puede ser {rol} de un proyecto")
    return usuario


async def _validar_product_owner(db: AsyncSession, id_usuario: int | None, id_area: int | None) -> None:
    if id_usuario is not None:
        await _usuario_activo(db, id_usuario, "Product Owner")
    if id_area is not None and await db.get(Area, id_area) is None:
        raise NotFoundError(f"Área con id {id_area} no existe")


def _opciones_lectura() -> list:
    """Lo que necesitan ProyectoRead / ProyectoDetalle sin cargas perezosas."""
    return [
        selectinload(Proyecto.etiquetas),
        selectinload(Proyecto.subproyectos).selectinload(Proyecto.etiquetas),
    ]


async def obtener_proyecto(db: AsyncSession, id_proyecto: int) -> Proyecto:
    stmt = (
        select(Proyecto)
        .where(Proyecto.id_proyecto == id_proyecto)
        .options(selectinload(Proyecto.empresas_impactadas), selectinload(Proyecto.padre), *_opciones_lectura())
        .execution_options(populate_existing=True)
    )
    proyecto = await db.scalar(stmt)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    proyecto.horas_en_tareas = await tarea_service.horas_en_tareas(db, id_proyecto)
    await desfase_service.aplicar(db, [proyecto])
    return proyecto


async def _validar_empresas_impactadas(db: AsyncSession, empresas: list[EmpresaImpactadaIn]) -> None:
    """Las empresas y áreas deben existir y cada área debe pertenecer a su empresa."""
    ids_empresas = {e.id_empresa for e in empresas}
    if not ids_empresas:
        return
    encontradas = set(await db.scalars(select(Empresa.id_empresa).where(Empresa.id_empresa.in_(ids_empresas))))
    faltantes = ids_empresas - encontradas
    if faltantes:
        raise NotFoundError(f"Empresas inexistentes: {sorted(faltantes)}")

    ids_areas = {e.id_area for e in empresas}
    empresa_de_area = dict(
        (await db.execute(select(Area.id_area, Area.id_empresa).where(Area.id_area.in_(ids_areas)))).all()
    )
    faltantes = ids_areas - empresa_de_area.keys()
    if faltantes:
        raise NotFoundError(f"Áreas inexistentes: {sorted(faltantes)}")
    for e in empresas:
        if empresa_de_area[e.id_area] != e.id_empresa:
            raise BusinessRuleError(f"El área {e.id_area} no pertenece a la empresa {e.id_empresa}")


async def _etiquetas_validas(db: AsyncSession, ids: list[int], departamentos: list[str]) -> list[Etiqueta]:
    """Las etiquetas deben existir y ser de alguno de los departamentos del proyecto."""
    ids = list(dict.fromkeys(ids))
    if not ids:
        return []
    etiquetas = list(await db.scalars(select(Etiqueta).where(Etiqueta.id_etiqueta.in_(ids))))
    faltantes = set(ids) - {e.id_etiqueta for e in etiquetas}
    if faltantes:
        raise NotFoundError(f"Etiquetas inexistentes: {sorted(faltantes)}")
    ajenas = [e.nombre for e in etiquetas if e.departamento not in departamentos]
    if ajenas:
        donde = ", ".join(departamentos) if departamentos else "ningún departamento (asígnale uno primero)"
        raise BusinessRuleError(f"Las etiquetas {', '.join(ajenas)} no son de {donde}")
    return etiquetas


def _departamentos(proyecto: Proyecto) -> list[str]:
    if proyecto.es_conjunto:
        return [h.departamento for h in proyecto.subproyectos]
    return [proyecto.departamento] if proyecto.departamento else []


async def _nuevo_proyecto(
    db: AsyncSession, departamento: DepartamentoProyecto, id_plantilla: int | None = None, **campos: Any
) -> Proyecto:
    """Proyecto de un departamento en su primera etapa, con una copia de las etapas de la plantilla elegida (o la base)."""
    proyecto = Proyecto(
        **campos,
        fecha_registro=date.today(),
        departamento=departamento.value,
        estado_proyecto=EstadoProyecto.SIN_ATENDER.value,
        porcentaje_avance=Decimal("0.00"),
        horas_presupuestadas_manual=campos.get("horas_presupuestadas") is not None,
    )
    await _copiar_plantilla(db, proyecto, departamento, id_plantilla)
    await configuracion_service.aplicar_presupuesto(db, proyecto)
    return proyecto


async def _copiar_plantilla(db: AsyncSession, proyecto: Proyecto, ambito: AmbitoPlantilla, id_plantilla: int | None) -> None:
    """Copia las etapas de la plantilla elegida (o la base del ámbito) y deja el proyecto en la primera."""
    elegida = await departamento_service.plantilla_para(db, ambito, id_plantilla)
    proyecto.id_plantilla_proyecto = elegida.id_plantilla_proyecto
    proyecto.etapa_actual = elegida.etapas[0].nombre
    proyecto.etapas = [
        EtapaProyecto(
            nombre_etapa=e.nombre, orden_secuencia=e.orden, descripcion=e.descripcion,
            estados_permitidos=list(e.estados_permitidos), horas_estimadas=Decimal("0.00"),
            estado_etapa=EstadoProyecto.SIN_ATENDER.value,
        )
        for e in elegida.etapas
    ]


def _datos_subproyecto(padre: Proyecto | ProyectoCreate, sub: SubproyectoIn) -> dict[str, Any]:
    return {
        "nombre_proyecto": f"{padre.nombre_proyecto} · {sub.departamento.value}"[:200],
        "lider_id": sub.lider_id,
        **{c: getattr(padre, c) for c in (
            "id_equipo_trabajo", "problema_oportunidad", "objetivo", "alcance", "fuera_de_alcance",
            "fecha_tentativa", "fecha_comprometida", *CAMPOS_PRODUCT_OWNER,
        )},
    }


async def crear_proyecto(db: AsyncSession, actor: Actor, data: ProyectoCreate) -> Proyecto:
    # Todo proyecto nace de una solicitud aprobada: lo arma su encargado o cualquier evaluador, y su líder es el encargado.
    if data.id_solicitud is None:
        raise BusinessRuleError("Un proyecto se crea desde una solicitud aprobada: indica id_solicitud")
    solicitud = await db.get(SolicitudDemanda, data.id_solicitud)
    if solicitud is None:
        raise NotFoundError(f"Solicitud con id {data.id_solicitud} no existe")
    exigir(demanda_service.puede_armar(actor, solicitud),
           "Solo su encargado, los Gerentes, el Director o el Administrador arman el proyecto")
    await _usuario_activo(db, data.lider_id, "Líder")
    for sub in data.subproyectos:
        await _usuario_activo(db, sub.lider_id, "Líder")
    await _validar_product_owner(db, data.product_owner_id, data.product_owner_id_area)
    if solicitud.estado_demanda == EstadoDemanda.RECHAZADO.value:
        raise BusinessRuleError("La solicitud está rechazada: reábrela antes de aprobarla")
    if solicitud.estado_demanda == EstadoDemanda.RETIRADA.value:
        raise BusinessRuleError("La solicitud fue retirada por quien la registró")
    if solicitud.estado_demanda == EstadoDemanda.BORRADOR.value:
        raise BusinessRuleError("La solicitud es un borrador: quien la registró aún no la envía")
    ya_usada = await db.scalar(select(Proyecto.id_proyecto).where(Proyecto.id_solicitud == data.id_solicitud))
    if ya_usada is not None:
        raise ConflictError(f"La solicitud {data.id_solicitud} ya está asociada al proyecto {ya_usada}")
    if solicitud.estado_demanda != EstadoDemanda.APROBADA.value:
        raise BusinessRuleError("La solicitud aún no se aprueba: Apruébala con su encargado antes de armar el proyecto")
    if data.lider_id != solicitud.id_encargado:
        raise BusinessRuleError("El líder es el encargado de la solicitud")
    # Los departamentos los decidió quien la aprobó; se cambian en la solicitud, no al armar.
    pedidos = {sub.departamento.value for sub in data.subproyectos} if data.es_conjunto else {data.departamento.value}
    if pedidos != set(solicitud.departamentos):
        raise BusinessRuleError(
            f"El proyecto debe ser de los departamentos aprobados en la solicitud: {', '.join(solicitud.departamentos)}"
        )

    await _validar_empresas_impactadas(db, data.empresas_impactadas)
    if data.id_equipo_trabajo is not None:
        await equipo_trabajo_service.existe(db, data.id_equipo_trabajo)
    fin = data.fecha_comprometida or data.fecha_tentativa
    if fin and fin < date.today():
        raise BusinessRuleError("La fecha de fin del proyecto no puede ser anterior a su registro (hoy)")

    departamentos = [s.departamento.value for s in data.subproyectos] if data.es_conjunto else [data.departamento.value]
    etiquetas = await _etiquetas_validas(db, data.etiquetas, departamentos)
    campos = data.model_dump(exclude={"empresas_impactadas", "subproyectos", "etiquetas", "departamento", "es_conjunto", "id_plantilla"})

    if data.es_conjunto:
        campos.pop("horas_presupuestadas")  # se consolida de los subproyectos
        proyecto = Proyecto(
            **campos, es_conjunto=True, estado_proyecto=EstadoProyecto.SIN_ATENDER.value,
            porcentaje_avance=Decimal("0.00"), horas_presupuestadas_manual=False,
        )
        await _copiar_plantilla(db, proyecto, AmbitoPlantilla.GENERAL, data.id_plantilla)
        for sub in data.subproyectos:
            hijo = await _nuevo_proyecto(db, sub.departamento, sub.id_plantilla, **_datos_subproyecto(data, sub))
            hijo.etiquetas = [e for e in etiquetas if e.departamento == sub.departamento]
            hijo.padre = proyecto
    else:
        proyecto = await _nuevo_proyecto(db, data.departamento, data.id_plantilla, **campos)

    proyecto.empresas_impactadas = [ProyectoEmpresaImpactada(**e.model_dump()) for e in data.empresas_impactadas]
    proyecto.etiquetas = etiquetas
    db.add(proyecto)

    solicitud.estado_demanda = EstadoDemanda.EN_EJECUCION.value
    await demanda_service.cerrar_aviso_encargado(db, solicitud.id_solicitud)

    await db.flush()
    # El historial de fechas arranca con las iniciales (del conjunto y de cada subproyecto).
    for p in [proyecto, *(proyecto.subproyectos if data.es_conjunto else [])]:
        historial_fechas_service.registrar_iniciales(db, actor, p)
    # Los adjuntos de la solicitud pasan a ser documentos del proyecto (del conjunto, si lo es).
    await db.execute(
        update(Documento).where(Documento.id_solicitud == solicitud.id_solicitud).values(id_proyecto=proyecto.id_proyecto)
    )
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion="alta",
        resumen=f"Armó el proyecto «{proyecto.nombre_proyecto}» de la solicitud «{solicitud.titulo}»",
    )
    # Solo un conjunto tiene la colección en memoria; en uno normal accederla dispararía una carga perezosa.
    for hijo in proyecto.subproyectos if data.es_conjunto else []:
        await semaforo_service.recalcular(db, hijo)
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    return await obtener_proyecto(db, proyecto.id_proyecto)


def _foto(proyecto: Proyecto) -> dict[str, Any]:
    foto = {c: getattr(proyecto, c) for c in ETIQUETAS_CAMPOS if c not in ("etiquetas", "empresas_impactadas")}
    foto["etiquetas"] = sorted(e.nombre for e in proyecto.etiquetas)
    foto["empresas_impactadas"] = sorted(
        f"{e.id_empresa}/{e.id_area or '-'}/{e.nivel_impacto}" for e in proyecto.empresas_impactadas
    )
    return foto


async def _registrar_edicion(db: AsyncSession, actor: Actor, proyecto: Proyecto, antes: dict[str, Any]) -> None:
    diff = auditoria_service.diferencias(antes, _foto(proyecto))
    if not diff:
        return
    partes = []
    for campo, (a, d) in diff.items():
        if campo in ("lider_id", "product_owner_id"):
            a, d = [(u.nombre if (u := await db.get(Usuario, i)) else "—") if i else "—" for i in (a, d)]
        if campo in ("problema_oportunidad", "objetivo", "alcance", "fuera_de_alcance", "empresas_impactadas"):
            partes.append(ETIQUETAS_CAMPOS[campo])  # textos largos: el antes y después quedan en `cambios`
        elif campo == "etiquetas":
            partes.append(f"Etiquetas: {', '.join(d) or '—'}")
        else:
            partes.append(f"{ETIQUETAS_CAMPOS[campo]}: {a if a is not None else '—'} → {d if d is not None else '—'}")
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion="edicion",
        resumen="Editó " + "; ".join(partes), cambios=diff,
    )


async def actualizar_proyecto(db: AsyncSession, actor: Actor, id_proyecto: int, data: ProyectoUpdate) -> Proyecto:
    proyecto = await obtener_proyecto(db, id_proyecto)
    cambios = data.model_dump(exclude_unset=True)
    # El coordinador de un conjunto también nombra a los líderes de sus subproyectos (solo eso).
    solo_lider = cambios.keys() <= {"lider_id"} and actor.asigna_lider(proyecto)
    exigir(actor.edita_proyecto(proyecto) or solo_lider, MSG_GESTION)
    antes = _foto(proyecto)

    for campo in ("nombre_proyecto", "problema_oportunidad", "objetivo", "alcance", "fuera_de_alcance", "lider_id",
                  "departamento", "etiquetas"):
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")

    if proyecto.es_conjunto and (CAMPOS_CONSOLIDADOS | {"departamento"}) & cambios.keys():
        raise BusinessRuleError(
            "El presupuesto de un proyecto conjunto se calcula a partir de sus subproyectos"
        )

    if "lider_id" in cambios and cambios["lider_id"] != proyecto.lider_id:
        exigir(actor.asigna_lider(proyecto), "Solo el Gerente del departamento, el Director, el Administrador o el coordinador del conjunto asignan al líder")
        await _usuario_activo(db, cambios["lider_id"], "Líder")

    if set(CAMPOS_PRODUCT_OWNER) & cambios.keys():  # se reemplazan los cuatro
        cambios |= {c: getattr(data, c) for c in CAMPOS_PRODUCT_OWNER}
        await _validar_product_owner(db, data.product_owner_id, data.product_owner_id_area)

    if "id_equipo_trabajo" in cambios and cambios["id_equipo_trabajo"] != proyecto.id_equipo_trabajo:
        if proyecto.id_proyecto_padre is not None:
            raise BusinessRuleError("Un subproyecto pertenece al equipo de trabajo de su conjunto: cámbialo en el conjunto")
        if cambios["id_equipo_trabajo"] is not None:
            await equipo_trabajo_service.existe(db, cambios["id_equipo_trabajo"])
        for hijo in proyecto.subproyectos if proyecto.es_conjunto else []:
            hijo.id_equipo_trabajo = cambios["id_equipo_trabajo"]

    if "departamento" in cambios:
        nuevo = cambios.pop("departamento").value
        if nuevo != proyecto.departamento:
            if proyecto.id_proyecto_padre is not None:
                raise BusinessRuleError("El departamento de un subproyecto no se puede cambiar")
            exigir(
                actor.alcance_total or (actor.gestiona_equipo and actor.departamento == nuevo),
                f"Solo el Gerente de {nuevo} o el Administrador pueden mover proyectos a ese departamento",
            )
            proyecto.departamento = nuevo
            if "etiquetas" not in cambios:  # las del departamento anterior dejan de aplicar
                proyecto.etiquetas = [e for e in proyecto.etiquetas if e.departamento == nuevo]

    if "etiquetas" in cambios:
        proyecto.etiquetas = await _etiquetas_validas(db, cambios.pop("etiquetas"), _departamentos(proyecto))

    if "empresas_impactadas" in cambios:
        cambios.pop("empresas_impactadas")
        if data.empresas_impactadas is None:
            raise BusinessRuleError("empresas_impactadas no puede ser nulo; envía [] para quitarlas todas")
        await _validar_empresas_impactadas(db, data.empresas_impactadas)
        # Se actualizan en sitio las que siguen (únicas por empresa + área), se agregan las nuevas
        # y delete-orphan borra las que ya no vienen.
        actuales = {(e.id_empresa, e.id_area): e for e in proyecto.empresas_impactadas}
        nuevas = []
        for e in data.empresas_impactadas:
            fila = actuales.get((e.id_empresa, e.id_area)) or ProyectoEmpresaImpactada(id_empresa=e.id_empresa, id_area=e.id_area)
            fila.nivel_impacto, fila.notas_impacto = e.nivel_impacto.value, e.notas_impacto
            nuevas.append(fila)
        proyecto.empresas_impactadas = nuevas

    motivo = cambios.pop("motivo_fechas", None)
    for campo in historial_fechas_service.CAMPOS:
        if campo not in cambios or cambios[campo] == getattr(proyecto, campo):
            continue
        anterior = getattr(proyecto, campo)
        if campo == "fecha_comprometida" and anterior is not None and not (motivo or "").strip():
            raise BusinessRuleError("Indica el motivo del cambio de la fecha comprometida")
        historial_fechas_service.registrar(db, actor, proyecto, campo, anterior, cambios[campo], motivo)

    for campo, valor in cambios.items():
        setattr(proyecto, campo, valor)
    if not proyecto.es_conjunto:
        if "horas_presupuestadas" in cambios:  # con valor se fija a mano; null vuelve al cálculo automático
            proyecto.horas_presupuestadas_manual = cambios["horas_presupuestadas"] is not None
        await configuracion_service.aplicar_presupuesto(db, proyecto)
        if (CAMPOS_CONSOLIDADOS | set(historial_fechas_service.CAMPOS)) & cambios.keys():
            await tarea_service.validar_proyecto_contra_tareas(db, proyecto)
    elif set(historial_fechas_service.CAMPOS) & cambios.keys() and proyecto.fecha_fin and proyecto.fecha_fin < proyecto.fecha_registro:
        raise BusinessRuleError("La fecha de fin del proyecto no puede ser anterior a su registro")

    await _registrar_edicion(db, actor, proyecto, antes)
    await semaforo_service.recalcular(db, proyecto)
    await db.commit()
    return await obtener_proyecto(db, id_proyecto)


async def _borrar(db: AsyncSession, proyecto: Proyecto) -> None:
    """Borra un proyecto (no conjunto) con todo lo que cuelga de él. Si venía de una solicitud de
    demanda, esta vuelve a 'Aprobada' (por armar, con su encargado) para poder originar otro proyecto, con sus adjuntos."""
    await db.execute(
        update(Documento).where(Documento.id_proyecto == proyecto.id_proyecto, Documento.id_solicitud.is_not(None))
        .values(id_proyecto=None, id_tarea=None, id_hito=None)
    )
    if proyecto.id_solicitud is not None:
        solicitud = await db.get(SolicitudDemanda, proyecto.id_solicitud)
        if solicitud is not None and solicitud.estado_demanda == EstadoDemanda.EN_EJECUCION.value:
            solicitud.estado_demanda = EstadoDemanda.APROBADA.value
    await db.delete(proyecto)


async def eliminar_proyecto(db: AsyncSession, actor: Actor, id_proyecto: int) -> None:
    """Borrado definitivo con todo lo que cuelga del proyecto. Un conjunto se borra con sus subproyectos."""
    exigir(actor.alcance_total, "Solo el Administrador o el Director pueden eliminar proyectos")
    proyecto = await obtener_proyecto(db, id_proyecto)
    ids = [proyecto.id_proyecto, *(h.id_proyecto for h in proyecto.subproyectos)]

    for hijo in proyecto.subproyectos:
        await _borrar(db, hijo)
    await db.flush()
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="baja",
        resumen=f"Proyecto «{proyecto.nombre_proyecto}» eliminado",
    )
    await _borrar(db, proyecto)
    if proyecto.id_proyecto_padre is not None:
        await conjunto_service.consolidar(db, await db.get(Proyecto, proyecto.id_proyecto_padre))
    await db.commit()
    await documento_service.borrar_de_proyectos(ids)


async def agregar_subproyecto(db: AsyncSession, actor: Actor, id_proyecto: int, data: SubproyectoIn) -> Proyecto:
    """Suma un departamento al conjunto: su subproyecto toma los textos y fechas del conjunto y las
    etapas de la plantilla del departamento."""
    padre = await obtener_proyecto(db, id_proyecto)
    if not padre.es_conjunto:
        raise BusinessRuleError("Solo un proyecto conjunto tiene subproyectos")
    exigir(
        actor.gestiona_proyecto(padre) or (actor.gestiona_equipo and actor.departamento == data.departamento),
        "Solo el líder del conjunto, el Gerente del departamento que se suma o el Administrador pueden hacerlo",
    )
    if EstadoProyecto(padre.estado_proyecto) in ESTADOS_FINALES:
        raise BusinessRuleError(f"El proyecto está '{padre.estado_proyecto}' y ya no admite cambios")
    if data.departamento.value in _departamentos(padre):
        raise ConflictError(f"{data.departamento.value} ya participa en este proyecto")
    await _usuario_activo(db, data.lider_id, "Líder")

    hijo = await _nuevo_proyecto(db, data.departamento, data.id_plantilla, **_datos_subproyecto(padre, data))
    hijo.id_proyecto_padre = padre.id_proyecto
    db.add(hijo)
    await semaforo_service.recalcular(db, hijo)
    if padre.estado_proyecto != EstadoProyecto.SIN_ATENDER.value:  # se suma a un conjunto ya iniciado
        hijo.estado_proyecto = EstadoProyecto.EN_CURSO.value
        await avance_service.recalcular(db, hijo, por_tareas=False)
    await db.flush()
    historial_fechas_service.registrar_iniciales(db, actor, hijo)
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=hijo.id_proyecto, id_proyecto=padre.id_proyecto, accion="alta",
        resumen=f"{data.departamento.value} se suma al proyecto conjunto",
    )
    await db.commit()
    return await obtener_proyecto(db, id_proyecto)


async def quitar_subproyecto(db: AsyncSession, actor: Actor, id_proyecto: int, id_subproyecto: int) -> Proyecto:
    """Quita un departamento del conjunto; solo si su subproyecto aún no tiene tareas."""
    padre = await obtener_proyecto(db, id_proyecto)
    exigir(actor.gestiona_proyecto(padre), "Solo el líder del conjunto o el Administrador pueden quitar departamentos")
    hijo = next((h for h in padre.subproyectos if h.id_proyecto == id_subproyecto), None)
    if hijo is None:
        raise NotFoundError(f"El proyecto {id_subproyecto} no es subproyecto de {id_proyecto}")
    if len(padre.subproyectos) <= 1:
        raise BusinessRuleError("Un proyecto conjunto debe conservar al menos un departamento")
    if await db.scalar(select(func.count()).where(Tarea.id_proyecto == id_subproyecto)):
        raise BusinessRuleError(f"El subproyecto de {hijo.departamento} ya tiene tareas y no se puede quitar")

    padre.etiquetas = [e for e in padre.etiquetas if e.departamento != hijo.departamento]
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=id_subproyecto, id_proyecto=padre.id_proyecto, accion="baja",
        resumen=f"{hijo.departamento} deja el proyecto conjunto «{padre.nombre_proyecto}»",
    )
    await _borrar(db, hijo)
    await conjunto_service.consolidar(db, padre)
    await db.commit()
    return await obtener_proyecto(db, id_proyecto)


async def _etapas(db: AsyncSession, id_proyecto: int) -> list[EtapaProyecto]:
    return list(await db.scalars(
        select(EtapaProyecto).where(EtapaProyecto.id_proyecto == id_proyecto).order_by(EtapaProyecto.orden_secuencia)
    ))


async def cambiar_estado(db: AsyncSession, actor: Actor, id_proyecto: int, data: ProyectoCambioEstado) -> Proyecto:
    """Cambio manual de ciclo (el avance lo calculan las tareas, ver avance_service):
    - Un proyecto `Finalizado` o `Cancelado` ya no admite cambios.
    - Se avanza de una etapa a la siguiente; se puede regresar a cualquier etapa anterior (retrabajo).
    - El estatus debe estar entre los permitidos por la etapa destino (al cambiar de etapa, por defecto `En curso`).
    - `Finalizado` fija `fecha_real_cierre` y el avance en 100 %.
    - Un conjunto solo mueve su etapa con las mismas reglas: su estatus se consolida de los subproyectos."""
    proyecto = await obtener_proyecto(db, id_proyecto)
    exigir(actor.edita_proyecto(proyecto), MSG_GESTION)
    if proyecto.es_conjunto and data.estado_proyecto is not None:
        raise BusinessRuleError("El estatus de un proyecto conjunto se consolida de sus subproyectos: solo cambia su etapa")
    estado_actual = EstadoProyecto(proyecto.estado_proyecto)
    if estado_actual in ESTADOS_FINALES:
        raise BusinessRuleError(f"El proyecto está '{estado_actual.value}' y ya no admite cambios de ciclo")

    etapas = await _etapas(db, id_proyecto)
    nombres = [e.nombre_etapa for e in etapas]
    i_origen = nombres.index(proyecto.etapa_actual) if proyecto.etapa_actual in nombres else 0
    if data.etapa_actual is not None and data.etapa_actual not in nombres:
        raise BusinessRuleError(f"'{data.etapa_actual}' no es una etapa de este proyecto")
    i_destino = nombres.index(data.etapa_actual) if data.etapa_actual else i_origen
    if i_destino > i_origen + 1:
        raise BusinessRuleError(f"Solo se puede avanzar a la siguiente etapa: '{nombres[i_origen + 1]}'")
    destino = etapas[i_destino]
    if proyecto.es_conjunto:
        if destino.nombre_etapa != proyecto.etapa_actual:
            auditoria_service.registrar(
                db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="ciclo",
                resumen=f"Etapa: «{proyecto.etapa_actual}» → «{destino.nombre_etapa}»",
                cambios={"etapa_actual": [proyecto.etapa_actual, destino.nombre_etapa]},
            )
        proyecto.etapa_actual = destino.nombre_etapa
        avance_service.sincronizar_etapas(etapas, destino.orden_secuencia, estado_actual)
        await db.commit()
        return await obtener_proyecto(db, id_proyecto)

    estado = data.estado_proyecto or (estado_actual if i_destino == i_origen else EstadoProyecto.EN_CURSO)
    if estado.value not in destino.estados_permitidos:
        permitidos = ", ".join(destino.estados_permitidos)
        raise BusinessRuleError(
            f"El estatus '{estado.value}' no está permitido en '{destino.nombre_etapa}'. Permitidos: {permitidos}"
        )

    ciclo = auditoria_service.diferencias(
        {"etapa_actual": proyecto.etapa_actual, "estado_proyecto": proyecto.estado_proyecto},
        {"etapa_actual": destino.nombre_etapa, "estado_proyecto": estado.value},
    )
    if ciclo:
        auditoria_service.registrar(
            db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="ciclo", cambios=ciclo,
            resumen="; ".join(
                f"{'Etapa' if c == 'etapa_actual' else 'Estatus'}: «{a}» → «{d}»" for c, (a, d) in ciclo.items()
            ),
        )
    proyecto.etapa_actual = destino.nombre_etapa
    proyecto.estado_proyecto = estado.value
    if estado == EstadoProyecto.FINALIZADO:
        proyecto.fecha_real_cierre = data.fecha_real_cierre or date.today()
        if proyecto.fecha_inicio and proyecto.fecha_real_cierre < proyecto.fecha_inicio:
            raise BusinessRuleError("La fecha real de cierre no puede ser anterior al inicio del proyecto")

    await avance_service.recalcular(db, proyecto, por_tareas=False)
    await db.commit()
    return await obtener_proyecto(db, id_proyecto)


async def iniciar_proyecto(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    """Fija el inicio real en hoy y deja el proyecto `En curso`. En un conjunto, inicia sus subproyectos sin iniciar:
    su estatus y su inicio se consolidan de ellos. Un subproyecto no se inicia por su cuenta."""
    proyecto = await obtener_proyecto(db, id_proyecto)
    exigir(actor.edita_proyecto(proyecto), MSG_GESTION)
    if proyecto.id_proyecto_padre is not None:
        raise BusinessRuleError("Un subproyecto inicia con su proyecto general: inícialo desde ahí")
    if proyecto.estado_proyecto != EstadoProyecto.SIN_ATENDER.value:
        raise BusinessRuleError(f"El proyecto ya no está 'Sin atender' (está '{proyecto.estado_proyecto}')")
    por_iniciar = (
        [h for h in proyecto.subproyectos if h.estado_proyecto == EstadoProyecto.SIN_ATENDER.value]
        if proyecto.es_conjunto else [proyecto]
    )
    if not por_iniciar:
        raise BusinessRuleError("El proyecto conjunto no tiene subproyectos por iniciar")
    for p in por_iniciar:
        p.estado_proyecto = EstadoProyecto.EN_CURSO.value
        auditoria_service.registrar(db, actor, entidad="proyecto", id_entidad=p.id_proyecto, accion="edicion", resumen="Inició el proyecto")
        await avance_service.recalcular(db, p, por_tareas=False)
    await db.commit()
    return await obtener_proyecto(db, id_proyecto)


def _filtros(
    p: Any, *, semaforo: Semaforo | None, id_empresa: int | None, estado: EstadoProyecto | None,
    etapa: str | None, lider_id: int | None, etiquetas: list[int] | None, buscar: str | None,
) -> list:
    """Condiciones sobre `p` (Proyecto o un alias). Una empresa se considera vinculada a un proyecto si es
    una de las empresas impactadas o si es la empresa solicitante de la demanda de origen."""
    filtros = []
    if buscar:
        patron = "%" + buscar.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        filtros.append(p.nombre_proyecto.ilike(patron, escape="\\"))
    if semaforo is not None:
        filtros.append(p.semaforo == semaforo.value)
    if estado is not None:
        filtros.append(p.estado_proyecto == estado.value)
    if etapa is not None:
        filtros.append(p.etapa_actual == etapa)
    if lider_id is not None:
        filtros.append(p.lider_id == lider_id)
    if id_empresa is not None:
        filtros.append(
            or_(
                p.empresas_impactadas.any(ProyectoEmpresaImpactada.id_empresa == id_empresa),
                p.solicitud.has(SolicitudDemanda.id_empresa == id_empresa),
            )
        )
    if etiquetas:
        filtros.append(p.etiquetas.any(Etiqueta.id_etiqueta.in_(etiquetas)))
    return filtros


async def listar_portafolio(
    db: AsyncSession,
    *,
    departamento: DepartamentoProyecto | None = None,
    departamentos: list[DepartamentoProyecto] | None = None,
    semaforo: Semaforo | None = None,
    id_empresa: int | None = None,
    estado: EstadoProyecto | None = None,
    etapa: str | None = None,
    lider_id: int | None = None,
    etiquetas: list[int] | None = None,
    buscar: str | None = None,
    id_equipo_trabajo: int | None = None,
    limit: int = 50,
    offset: int = 0,
    visibles: Any = None,
) -> tuple[list[Proyecto], int]:
    """Portafolio de primer nivel: proyectos normales y conjuntos (con sus subproyectos anidados).

    Con `departamento`, el espacio de ese departamento: sus proyectos y los conjuntos en que participa; con
    `departamentos`, igual pero con cualquiera de ellos (en que participe al menos uno).
    Un conjunto cumple cada filtro si lo cumple él o alguno de sus subproyectos (de esos departamentos, si se indican);
    `etiquetas` cumple si tiene cualquiera de ellas; `buscar`, si su nombre contiene el texto. `visibles`: condición
    de visibilidad del rol (un conjunto se ve entero o no se ve)."""
    deptos = [d.value for d in ([departamento] if departamento is not None else departamentos or [])]
    hijo = aliased(Proyecto)
    de_hijo = [hijo.id_proyecto_padre == Proyecto.id_proyecto]
    if deptos:
        de_hijo.append(hijo.departamento.in_(deptos))

    filtros = [Proyecto.id_proyecto_padre.is_(None)]
    if visibles is not None:
        filtros.append(visibles)
    if id_equipo_trabajo is not None:  # los subproyectos comparten el de su conjunto
        filtros.append(Proyecto.id_equipo_trabajo == id_equipo_trabajo)
    if deptos:
        filtros.append(or_(Proyecto.departamento.in_(deptos), exists().where(*de_hijo)))
    criterios = dict(
        semaforo=semaforo, id_empresa=id_empresa, estado=estado, etapa=etapa, lider_id=lider_id, etiquetas=etiquetas,
        buscar=(buscar or "").strip() or None,
    )
    propios, de_hijos = _filtros(Proyecto, **criterios), _filtros(hijo, **criterios)
    filtros += [
        or_(propio, and_(Proyecto.es_conjunto, exists().where(*de_hijo, en_hijo)))
        for propio, en_hijo in zip(propios, de_hijos)
    ]

    total = await db.scalar(select(func.count()).select_from(Proyecto).where(*filtros))
    result = await db.scalars(
        select(Proyecto).where(*filtros).options(*_opciones_lectura())
        .order_by(Proyecto.id_proyecto.desc()).limit(limit).offset(offset)
    )
    items = list(result)
    await desfase_service.aplicar(db, items)
    return items, total or 0


async def actualizar_etapa(
    db: AsyncSession, actor: Actor, id_proyecto: int, id_etapa: int, data: EtapaUpdate
) -> EtapaProyecto:
    exigir(actor.edita_proyecto(await obtener_proyecto(db, id_proyecto)), MSG_GESTION)
    etapa = await db.get(EtapaProyecto, id_etapa)
    if etapa is None or etapa.id_proyecto != id_proyecto:
        raise NotFoundError(f"La etapa {id_etapa} no existe en el proyecto {id_proyecto}")

    cambios = data.model_dump(exclude_unset=True)
    if "horas_estimadas" in cambios and cambios["horas_estimadas"] is None:
        raise BusinessRuleError("horas_estimadas no puede ser nulo")
    antes = {c: getattr(etapa, c) for c in cambios}
    for campo, valor in cambios.items():
        setattr(etapa, campo, valor)
    diff = auditoria_service.diferencias(antes, cambios)
    if diff:
        auditoria_service.registrar(
            db, actor, entidad="proyecto", id_entidad=id_proyecto, accion="edicion", cambios=diff,
            resumen=f"Editó la etapa «{etapa.nombre_etapa}»: {', '.join(diff)}",
        )
    if etapa.fecha_inicio_est and etapa.fecha_fin_est and etapa.fecha_fin_est < etapa.fecha_inicio_est:
        raise BusinessRuleError("fecha_fin_est no puede ser anterior a fecha_inicio_est")

    await semaforo_service.recalcular(db, await obtener_proyecto(db, id_proyecto))
    await db.commit()
    await db.refresh(etapa)
    return etapa


async def listar_etapas(db: AsyncSession, id_proyecto: int) -> list[EtapaProyecto]:
    await obtener_proyecto(db, id_proyecto)
    return await _etapas(db, id_proyecto)


async def _con_horas_en_tareas(db: AsyncSession, asignaciones: list[AsignacionRecurso]) -> list[AsignacionRead]:
    """Agrega a cada asignación las horas estimadas de las tareas de esa persona en el proyecto."""
    proyectos = {a.id_proyecto for a in asignaciones}
    filas = await db.execute(
        select(Tarea.id_usuario, Tarea.id_proyecto, func.sum(Tarea.horas_asignadas))
        .where(Tarea.id_proyecto.in_(proyectos))
        .group_by(Tarea.id_usuario, Tarea.id_proyecto)
    ) if proyectos else []
    horas = {(u, p): h for u, p, h in filas}
    return [
        AsignacionRead.model_validate(a).model_copy(update={"horas_en_tareas": horas.get((a.id_usuario, a.id_proyecto), Decimal(0))})
        for a in asignaciones
    ]


async def asignar_recurso(db: AsyncSession, actor: Actor, id_proyecto: int, data: AsignacionCreate) -> AsignacionRead:
    proyecto = await obtener_proyecto(db, id_proyecto)
    exigir(
        actor.edita_proyecto(proyecto),
        "Solo el líder del proyecto, el Gerente de su departamento o el Administrador pueden asignar recursos",
    )
    if EstadoProyecto(proyecto.estado_proyecto) in ESTADOS_FINALES:
        raise BusinessRuleError(f"No se pueden asignar recursos a un proyecto en estado '{proyecto.estado_proyecto}'")

    usuario = await _usuario_activo(db, data.id_usuario, "Usuario")

    duplicada = await db.scalar(
        select(AsignacionRecurso.id_asignacion).where(
            AsignacionRecurso.id_usuario == data.id_usuario, AsignacionRecurso.id_proyecto == id_proyecto
        )
    )
    if duplicada is not None:
        raise ConflictError(f"El usuario {data.id_usuario} ya está asignado al proyecto {id_proyecto}")

    asignacion = AsignacionRecurso(id_proyecto=id_proyecto, **data.model_dump())
    db.add(asignacion)
    await db.flush()
    auditoria_service.registrar(
        db, actor, entidad="asignacion", id_entidad=asignacion.id_asignacion, id_proyecto=id_proyecto,
        id_usuario_afectado=usuario.id_usuario,
        accion="alta",
        resumen=f"Asignado a «{proyecto.nombre_proyecto}» como {data.perfil_requerido}",
    )
    await db.commit()
    await db.refresh(asignacion)
    return (await _con_horas_en_tareas(db, [asignacion]))[0]


async def proyectos_de_candidato(db: AsyncSession, actor: Actor, id_proyecto: int, id_usuario: int) -> list[AsignacionPersonaRead]:
    """Al asignar a una persona, quien gestiona el proyecto ve todos sus proyectos abiertos, sin importar el departamento."""
    exigir(
        actor.edita_proyecto(await obtener_proyecto(db, id_proyecto)),
        "Solo el líder del proyecto, el Gerente de su departamento o el Administrador pueden asignar recursos",
    )
    return await equipo_service.asignaciones_abiertas_de_candidato(db, actor, id_usuario)


async def listar_asignaciones(db: AsyncSession, id_proyecto: int) -> list[AsignacionRead]:
    await obtener_proyecto(db, id_proyecto)
    result = await db.scalars(
        select(AsignacionRecurso).where(AsignacionRecurso.id_proyecto == id_proyecto).order_by(AsignacionRecurso.id_asignacion)
    )
    return await _con_horas_en_tareas(db, list(result))
