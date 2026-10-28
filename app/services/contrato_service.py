"""Contratos de proveedores en un proyecto y sus pagos.

- Un contrato vive en el proyecto de primer nivel (uno normal o un conjunto): sus tareas pueden estar en cualquier parte
  de la familia. Consultado desde un subproyecto, se ven los del conjunto.
- Los gestiona quien gestiona el proyecto y además ve costos (Gerente o Administrador): son dinero.
- Pagos: su suma no excede el monto del contrato. Un pago ligado a un entregable se libera al aprobarse; sin entregable
  (p. ej. un anticipo) está liberado desde el inicio. Solo se registra como pagado lo liberado.
- Avance del proveedor: sus tareas, sus entregables y las tareas de la DTI que lo esperan (dependencias), para el
  seguimiento con el proveedor."""
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.enums import EstadoHito, EstadoPago, EstadoProyecto, EstadoTarea
from app.models.operacion import HitoEntregable, Tarea, TareaDependencia
from app.models.organizacion import Usuario
from app.models.proveedor import ContratoProveedor, PagoProveedor
from app.models.proyecto import Proyecto
from app.schemas.proveedor import (
    AvanceProveedor, ContratoIn, ContratoProyectoRead, ContratoRead, ContratoUpdate, PagoIn, PagoRead, PagoUpdate,
)
from app.schemas.tarea import TareaRelacionada
from app.services import auditoria_service, conjunto_service, proveedor_service, visibilidad

MSG_GESTION = "Solo el Administrador o un Gerente que gestione el proyecto pueden administrar sus contratos con proveedores"
CERO = Decimal("0.00")
ABIERTOS = (EstadoHito.PENDIENTE.value, EstadoHito.RECHAZADO.value)


def estado_pago(pago: PagoProveedor) -> EstadoPago:
    if pago.fecha_pago is not None:
        return EstadoPago.PAGADO
    if pago.hito is None or pago.hito.estado_hito == EstadoHito.APROBADO.value:
        return EstadoPago.LIBERADO
    return EstadoPago.PROGRAMADO


def _dinero(valor: Decimal) -> str:
    return f"${valor:,.2f}"


# ---------- Lectura ----------
def _consulta():
    return select(ContratoProveedor).options(
        selectinload(ContratoProveedor.proveedor), selectinload(ContratoProveedor.responsable),
        selectinload(ContratoProveedor.proyecto), selectinload(ContratoProveedor.pagos).selectinload(PagoProveedor.hito),
    )


async def _avances(db: AsyncSession, contratos: list[ContratoProveedor]) -> dict[int, AvanceProveedor]:
    """Por contrato: tareas y entregables del proveedor en la familia del proyecto, y quién lo espera."""
    if not contratos:
        return {}
    hoy = date.today()
    familias = {c.id_proyecto: await conjunto_service.ids_familia(db, c.proyecto) for c in contratos}
    proyectos = {i for f in familias.values() for i in f}
    proveedores = {c.id_proveedor for c in contratos}
    raiz = {i: r for r, f in familias.items() for i in f}

    # Tareas del proveedor, por (raíz, proveedor).
    tareas: dict[tuple[int, int], list[tuple[int, str, date]]] = defaultdict(list)
    for id_tarea, id_proyecto, id_proveedor, estado, fin in await db.execute(
        select(Tarea.id_tarea, Tarea.id_proyecto, Tarea.id_proveedor, Tarea.estado, Tarea.fecha_fin)
        .where(Tarea.id_proyecto.in_(proyectos), Tarea.id_proveedor.in_(proveedores))
    ):
        tareas[(raiz[id_proyecto], id_proveedor)].append((id_tarea, estado, fin))

    # Tareas de otros que esperan alguna tarea del proveedor sin terminar.
    espera, dep = aliased(Tarea), aliased(Tarea)
    esperando: dict[tuple[int, int], dict[int, TareaRelacionada]] = defaultdict(dict)
    for t, id_proveedor, nombre, departamento in await db.execute(
        select(espera, dep.id_proveedor, Proyecto.nombre_proyecto, Proyecto.departamento)
        .join(TareaDependencia, TareaDependencia.id_tarea == espera.id_tarea)
        .join(dep, dep.id_tarea == TareaDependencia.id_dependencia)
        .join(Proyecto, Proyecto.id_proyecto == espera.id_proyecto)
        .where(
            dep.id_proyecto.in_(proyectos), dep.id_proveedor.in_(proveedores), dep.estado != EstadoTarea.FINALIZADO.value,
            espera.estado != EstadoTarea.FINALIZADO.value,
            or_(espera.id_proveedor.is_(None), espera.id_proveedor != dep.id_proveedor),
        )
        .order_by(espera.fecha_fin, espera.id_tarea)
    ):
        esperando[(raiz[t.id_proyecto], id_proveedor)][t.id_tarea] = TareaRelacionada(
            id_tarea=t.id_tarea, titulo=t.titulo, estado=t.estado, id_proyecto=t.id_proyecto, nombre_proyecto=nombre,
            departamento=departamento,
        )

    # Entregables: los de sus tareas y los que liberan sus pagos.
    ids_tareas = [i for lista in tareas.values() for i, _, _ in lista]
    hitos_tarea = defaultdict(list)
    if ids_tareas:
        for h in await db.scalars(select(HitoEntregable).where(HitoEntregable.id_tarea.in_(ids_tareas))):
            hitos_tarea[h.id_tarea].append(h)

    resultado = {}
    for c in contratos:
        propias = tareas.get((c.id_proyecto, c.id_proveedor), [])
        finalizadas = sum(e == EstadoTarea.FINALIZADO.value for _, e, _ in propias)
        hitos = {h.id_hito: h for i, _, _ in propias for h in hitos_tarea[i]}
        hitos |= {p.hito.id_hito: p.hito for p in c.pagos if p.hito is not None}
        resultado[c.id_contrato] = AvanceProveedor(
            tareas=len(propias), finalizadas=finalizadas,
            vencidas=sum(e != EstadoTarea.FINALIZADO.value and fin < hoy for _, e, fin in propias),
            porcentaje=(Decimal(finalizadas * 100) / len(propias)).quantize(Decimal("0.01")) if propias else CERO,
            entregables_pendientes=sum(h.estado_hito != EstadoHito.APROBADO.value for h in hitos.values()),
            entregables_atrasados=sum(
                h.estado_hito in ABIERTOS and h.fecha_comprometida is not None and h.fecha_comprometida < hoy for h in hitos.values()
            ),
            esperando=list(esperando.get((c.id_proyecto, c.id_proveedor), {}).values()),
        )
    return resultado


def _leer(c: ContratoProveedor, avance: AvanceProveedor, ve_montos: bool) -> dict:
    estados = {p.id_pago: estado_pago(p) for p in c.pagos}
    programado = sum((p.monto for p in c.pagos), CERO)
    pagado = sum((p.monto for p in c.pagos if estados[p.id_pago] == EstadoPago.PAGADO), CERO)
    liberado = sum((p.monto for p in c.pagos if estados[p.id_pago] == EstadoPago.LIBERADO), CERO)
    monto = (lambda v: v) if ve_montos else (lambda _: None)
    return dict(
        id_contrato=c.id_contrato, id_proyecto=c.id_proyecto, id_proveedor=c.id_proveedor, nombre_proveedor=c.proveedor.nombre,
        proveedor_activo=c.proveedor.activo, contacto_nombre=c.proveedor.contacto_nombre,
        contacto_correo=c.proveedor.contacto_correo, contacto_telefono=c.proveedor.contacto_telefono,
        numero_contrato=c.numero_contrato, alcance=c.alcance, fecha_inicio=c.fecha_inicio, fecha_fin=c.fecha_fin,
        id_responsable=c.id_responsable, nombre_responsable=c.responsable.nombre if c.responsable else None,
        fecha_creacion=c.fecha_creacion,
        monto_total=monto(c.monto_total), monto_programado=monto(programado), monto_liberado=monto(liberado),
        monto_pagado=monto(pagado), monto_sin_programar=monto(max(c.monto_total - programado, CERO)),
        pagos=[
            PagoRead(
                id_pago=p.id_pago, concepto=p.concepto, monto=monto(p.monto), id_hito=p.id_hito,
                nombre_hito=p.hito.nombre_entregable if p.hito else None, estado_hito=p.hito.estado_hito if p.hito else None,
                fecha_programada=p.fecha_programada, fecha_pago=p.fecha_pago, referencia=p.referencia, estado=estados[p.id_pago],
            )
            for p in c.pagos
        ],
        avance=avance,
    )


async def _leer_todos(db: AsyncSession, actor: Actor, contratos: list[ContratoProveedor]) -> list[ContratoRead]:
    avances = await _avances(db, contratos)
    return [ContratoRead(**_leer(c, avances[c.id_contrato], actor.ve_costos)) for c in contratos]


async def _raiz(db: AsyncSession, id_proyecto: int) -> Proyecto:
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    return await db.get(Proyecto, proyecto.id_proyecto_padre) if proyecto.id_proyecto_padre else proyecto


async def listar(db: AsyncSession, actor: Actor, id_proyecto: int) -> list[ContratoRead]:
    """Los del proyecto o, desde un subproyecto, los de su conjunto."""
    await visibilidad.exigir_proyecto(db, actor, id_proyecto)
    raiz = await _raiz(db, id_proyecto)
    stmt = _consulta().where(ContratoProveedor.id_proyecto == raiz.id_proyecto).execution_options(populate_existing=True)
    contratos = sorted(await db.scalars(stmt), key=lambda c: c.proveedor.nombre.lower())
    return await _leer_todos(db, actor, contratos)


async def listar_de_proveedor(db: AsyncSession, actor: Actor, id_proveedor: int) -> list[ContratoProyectoRead]:
    """Los contratos de un proveedor en los proyectos que quien consulta puede ver."""
    await proveedor_service.existe(db, id_proveedor)
    stmt = _consulta().join(Proyecto, Proyecto.id_proyecto == ContratoProveedor.id_proyecto).where(
        ContratoProveedor.id_proveedor == id_proveedor
    )
    visibles = visibilidad.condicion(actor)
    if visibles is not None:
        stmt = stmt.where(visibles)
    contratos = list(await db.scalars(stmt.order_by(ContratoProveedor.fecha_creacion.desc())))
    avances = await _avances(db, contratos)
    return [
        ContratoProyectoRead(
            **_leer(c, avances[c.id_contrato], actor.ve_costos), nombre_proyecto=c.proyecto.nombre_proyecto,
            estado_proyecto=c.proyecto.estado_proyecto,
        )
        for c in contratos
    ]


async def _obtener(db: AsyncSession, id_proyecto: int, id_contrato: int) -> ContratoProveedor:
    contrato = await db.scalar(_consulta().where(ContratoProveedor.id_contrato == id_contrato).execution_options(populate_existing=True))
    if contrato is None or contrato.id_proyecto != id_proyecto:
        raise NotFoundError(f"El contrato {id_contrato} no existe en el proyecto {id_proyecto}")
    return contrato


async def _leer_uno(db: AsyncSession, actor: Actor, id_proyecto: int, id_contrato: int) -> ContratoRead:
    return (await _leer_todos(db, actor, [await _obtener(db, id_proyecto, id_contrato)]))[0]


# ---------- Para otros servicios ----------
async def proveedores_contratados(db: AsyncSession, proyecto: Proyecto) -> set[int]:
    """Proveedores con contrato en el proyecto de primer nivel de `proyecto`: los que pueden tener tareas en él."""
    raiz = proyecto.id_proyecto_padre or proyecto.id_proyecto
    return set(await db.scalars(select(ContratoProveedor.id_proveedor).where(ContratoProveedor.id_proyecto == raiz)))


async def exigir_hitos_sin_pagos(db: AsyncSession, ids_hitos: list[int]) -> None:
    """Un entregable que libera un pago no se elimina (el pago quedaría liberado sin que nadie aprobara nada)."""
    if not ids_hitos:
        return
    concepto = await db.scalar(select(PagoProveedor.concepto).where(PagoProveedor.id_hito.in_(ids_hitos)).limit(1))
    if concepto is not None:
        raise BusinessRuleError(f"El entregable libera el pago «{concepto}» de un proveedor: desvincúlalo del pago primero")


async def montos(db: AsyncSession, id_proyecto: int) -> list[tuple[str, Decimal, Decimal]]:
    """(proveedor, monto del contrato, pagado) de los contratos del proyecto, para su costo."""
    filas = await db.scalars(_consulta().where(ContratoProveedor.id_proyecto == id_proyecto))
    return sorted(
        (
            (c.proveedor.nombre, c.monto_total, sum((p.monto for p in c.pagos if p.fecha_pago is not None), CERO))
            for c in filas
        ),
        key=lambda m: m[0].lower(),
    )


async def _recalcular_costo(db: AsyncSession, proyecto: Proyecto) -> None:
    """Contratos y pagos cambian el costo planeado y el devengado: el semáforo de costo se recalcula."""
    from app.services import semaforo_service  # evita el ciclo de importación

    await semaforo_service.recalcular(db, proyecto)


# ---------- Contratos ----------
def _exigir_gestion(actor: Actor, proyecto: Proyecto) -> None:
    exigir(actor.ve_costos and actor.gestiona_proyecto(proyecto), MSG_GESTION)


def _abierto(proyecto: Proyecto) -> None:
    if EstadoProyecto(proyecto.estado_proyecto) in ESTADOS_FINALES:
        raise BusinessRuleError(f"El proyecto está '{proyecto.estado_proyecto}': sus contratos ya no admiten cambios")


async def _proyecto_gestionable(db: AsyncSession, actor: Actor, id_proyecto: int) -> Proyecto:
    proyecto = await db.get(Proyecto, id_proyecto)
    if proyecto is None:
        raise NotFoundError(f"Proyecto con id {id_proyecto} no existe")
    if proyecto.id_proyecto_padre is not None:
        padre = await db.get(Proyecto, proyecto.id_proyecto_padre)
        raise BusinessRuleError(f"Los proveedores se registran en el proyecto conjunto «{padre.nombre_proyecto}»")
    _exigir_gestion(actor, proyecto)
    _abierto(proyecto)
    return proyecto


async def _validar_responsable(db: AsyncSession, id_usuario: int | None) -> None:
    if id_usuario is None:
        return
    usuario = await db.get(Usuario, id_usuario)
    if usuario is None or not usuario.activo:
        raise BusinessRuleError(f"Usuario con id {id_usuario} no existe o está inactivo")


def _registrar(db: AsyncSession, actor: Actor, proyecto: Proyecto, accion: str, resumen: str, cambios: dict | None = None) -> None:
    auditoria_service.registrar(
        db, actor, entidad="proyecto", id_entidad=proyecto.id_proyecto, accion=accion, resumen=resumen, cambios=cambios,
    )


async def crear(db: AsyncSession, actor: Actor, id_proyecto: int, data: ContratoIn) -> ContratoRead:
    proyecto = await _proyecto_gestionable(db, actor, id_proyecto)
    proveedor = await proveedor_service.exigir_activo(db, data.id_proveedor)
    await _validar_responsable(db, data.id_responsable)
    if await db.scalar(select(exists().where(
        ContratoProveedor.id_proyecto == id_proyecto, ContratoProveedor.id_proveedor == data.id_proveedor,
    ))):
        raise ConflictError(f"«{proveedor.nombre}» ya tiene contrato en este proyecto")
    contrato = ContratoProveedor(
        id_proyecto=id_proyecto, **data.model_dump(exclude={"numero_contrato", "alcance"}),
        numero_contrato=(data.numero_contrato or "").strip() or None, alcance=(data.alcance or "").strip() or None,
    )
    db.add(contrato)
    await db.flush()
    _registrar(db, actor, proyecto, "edicion", f"Agregó al proveedor «{proveedor.nombre}» (contrato por {_dinero(contrato.monto_total)})")
    await _recalcular_costo(db, proyecto)
    await db.commit()
    return await _leer_uno(db, actor, id_proyecto, contrato.id_contrato)


async def actualizar(db: AsyncSession, actor: Actor, id_proyecto: int, id_contrato: int, data: ContratoUpdate) -> ContratoRead:
    proyecto = await _proyecto_gestionable(db, actor, id_proyecto)
    contrato = await _obtener(db, id_proyecto, id_contrato)
    cambios = data.model_dump(exclude_unset=True)
    if "monto_total" in cambios:
        if cambios["monto_total"] is None:
            raise BusinessRuleError("monto_total no puede ser nulo")
        programado = sum((p.monto for p in contrato.pagos), CERO)
        if cambios["monto_total"] < programado:
            raise BusinessRuleError(f"El monto no puede ser menor que la suma de sus pagos ({_dinero(programado)})")
    if "id_responsable" in cambios:
        await _validar_responsable(db, cambios["id_responsable"])
    for campo in ("numero_contrato", "alcance"):
        if campo in cambios:
            cambios[campo] = (cambios[campo] or "").strip() or None
    antes = {c: getattr(contrato, c) for c in cambios}
    for campo, valor in cambios.items():
        setattr(contrato, campo, valor)
    if contrato.fecha_inicio and contrato.fecha_fin and contrato.fecha_fin < contrato.fecha_inicio:
        raise BusinessRuleError("La fecha de fin no puede ser anterior a la de inicio")
    diff = auditoria_service.diferencias(antes, {c: getattr(contrato, c) for c in cambios})
    if diff:
        _registrar(db, actor, proyecto, "edicion", f"Contrato de «{contrato.proveedor.nombre}»: {', '.join(diff)}", diff)
    await _recalcular_costo(db, proyecto)
    await db.commit()
    return await _leer_uno(db, actor, id_proyecto, id_contrato)


async def eliminar(db: AsyncSession, actor: Actor, id_proyecto: int, id_contrato: int) -> None:
    """No si el proveedor tiene tareas en el proyecto o ya se le pagó algo."""
    proyecto = await _proyecto_gestionable(db, actor, id_proyecto)
    contrato = await _obtener(db, id_proyecto, id_contrato)
    familia = await conjunto_service.ids_familia(db, proyecto)
    if await db.scalar(select(exists().where(Tarea.id_proyecto.in_(familia), Tarea.id_proveedor == contrato.id_proveedor))):
        raise ConflictError(f"«{contrato.proveedor.nombre}» tiene tareas en el proyecto: reasígnalas o elimínalas primero")
    if any(p.fecha_pago is not None for p in contrato.pagos):
        raise ConflictError(f"Ya hay pagos registrados a «{contrato.proveedor.nombre}»: el contrato se conserva como historia")
    _registrar(db, actor, proyecto, "edicion", f"Quitó al proveedor «{contrato.proveedor.nombre}»")
    await db.delete(contrato)
    await _recalcular_costo(db, proyecto)
    await db.commit()


# ---------- Pagos ----------
async def _validar_hito(db: AsyncSession, proyecto: Proyecto, id_hito: int | None) -> None:
    if id_hito is None:
        return
    hito = await db.get(HitoEntregable, id_hito)
    if hito is None or hito.id_proyecto not in await conjunto_service.ids_familia(db, proyecto):
        raise NotFoundError(f"El entregable {id_hito} no existe en este proyecto")


def _validar_suma(contrato: ContratoProveedor, monto: Decimal, *, excluir: int | None = None) -> None:
    otros = sum((p.monto for p in contrato.pagos if p.id_pago != excluir), CERO)
    if otros + monto > contrato.monto_total:
        disponible = max(contrato.monto_total - otros, CERO)
        raise BusinessRuleError(
            f"Los pagos excederían el contrato ({_dinero(contrato.monto_total)}): quedan {_dinero(disponible)} por programar"
        )


def _pago(contrato: ContratoProveedor, id_pago: int) -> PagoProveedor:
    pago = next((p for p in contrato.pagos if p.id_pago == id_pago), None)
    if pago is None:
        raise NotFoundError(f"El pago {id_pago} no existe en el contrato {contrato.id_contrato}")
    return pago


async def crear_pago(db: AsyncSession, actor: Actor, id_proyecto: int, id_contrato: int, data: PagoIn) -> ContratoRead:
    proyecto = await _proyecto_gestionable(db, actor, id_proyecto)
    contrato = await _obtener(db, id_proyecto, id_contrato)
    await _validar_hito(db, proyecto, data.id_hito)
    _validar_suma(contrato, data.monto)
    contrato.pagos.append(PagoProveedor(**data.model_dump(exclude={"concepto"}), concepto=data.concepto.strip()))
    _registrar(db, actor, proyecto, "edicion", f"Programó el pago «{data.concepto.strip()}» a «{contrato.proveedor.nombre}» por {_dinero(data.monto)}")
    await _recalcular_costo(db, proyecto)
    await db.commit()
    return await _leer_uno(db, actor, id_proyecto, id_contrato)


async def actualizar_pago(
    db: AsyncSession, actor: Actor, id_proyecto: int, id_contrato: int, id_pago: int, data: PagoUpdate,
) -> ContratoRead:
    proyecto = await _proyecto_gestionable(db, actor, id_proyecto)
    contrato = await _obtener(db, id_proyecto, id_contrato)
    pago = _pago(contrato, id_pago)
    cambios = data.model_dump(exclude_unset=True)
    for campo in ("concepto", "monto"):
        if campo in cambios and cambios[campo] is None:
            raise BusinessRuleError(f"{campo} no puede ser nulo")
    if pago.fecha_pago is not None and {"monto", "id_hito"} & cambios.keys() and cambios.get("fecha_pago", pago.fecha_pago) is not None:
        raise BusinessRuleError("El pago ya se registró: deshaz el registro para cambiar su monto o su entregable")
    if "monto" in cambios:
        _validar_suma(contrato, cambios["monto"], excluir=id_pago)
    if "id_hito" in cambios:
        await _validar_hito(db, proyecto, cambios["id_hito"])
    if "concepto" in cambios:
        cambios["concepto"] = cambios["concepto"].strip()
    if "referencia" in cambios:
        cambios["referencia"] = (cambios["referencia"] or "").strip() or None

    pagaba = pago.fecha_pago is not None
    for campo, valor in cambios.items():
        setattr(pago, campo, valor)
    if pago.fecha_pago is None:
        pago.referencia = None
    await db.flush()
    await db.refresh(pago, ["hito"])
    if pago.fecha_pago is not None and not pagaba:
        if pago.hito is not None and pago.hito.estado_hito != EstadoHito.APROBADO.value:
            raise BusinessRuleError(f"El pago se libera al aprobar «{pago.hito.nombre_entregable}», que aún está '{pago.hito.estado_hito}'")
        _registrar(db, actor, proyecto, "edicion", f"Registró el pago «{pago.concepto}» a «{contrato.proveedor.nombre}» ({_dinero(pago.monto)})")
    elif pagaba and pago.fecha_pago is None:
        _registrar(db, actor, proyecto, "edicion", f"Deshizo el registro del pago «{pago.concepto}» a «{contrato.proveedor.nombre}»")
    await _recalcular_costo(db, proyecto)
    await db.commit()
    return await _leer_uno(db, actor, id_proyecto, id_contrato)


async def eliminar_pago(db: AsyncSession, actor: Actor, id_proyecto: int, id_contrato: int, id_pago: int) -> ContratoRead:
    proyecto = await _proyecto_gestionable(db, actor, id_proyecto)
    contrato = await _obtener(db, id_proyecto, id_contrato)
    pago = _pago(contrato, id_pago)
    if pago.fecha_pago is not None:
        raise BusinessRuleError("El pago ya se registró: deshaz el registro antes de eliminarlo")
    contrato.pagos.remove(pago)
    _registrar(db, actor, proyecto, "edicion", f"Eliminó el pago «{pago.concepto}» a «{contrato.proveedor.nombre}»")
    await _recalcular_costo(db, proyecto)
    await db.commit()
    return await _leer_uno(db, actor, id_proyecto, id_contrato)
