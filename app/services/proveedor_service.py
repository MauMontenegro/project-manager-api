"""Catálogo de proveedores externos. Lo administran los Gerentes y el Administrador; cualquiera lo consulta.

Un proveedor en uso (contratos, tareas o recursos externos) no se elimina: se desactiva, y deja de ofrecerse para
contratos y recursos nuevos sin perder su historia."""
from decimal import Decimal

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import Actor, exigir
from app.models.ciclo_vida import ESTADOS_FINALES
from app.models.operacion import Tarea
from app.models.organizacion import Usuario
from app.models.proveedor import ContratoProveedor, PagoProveedor, Proveedor
from app.models.proyecto import Proyecto
from app.schemas.proveedor import ProveedorIn, ProveedorRead, ProveedorUpdate
from app.services import auditoria_service, visibilidad

MSG_GESTION = "Solo los Gerentes o el Administrador pueden administrar el catálogo de proveedores"
CERRADOS = [e.value for e in ESTADOS_FINALES]
CAMPOS_TEXTO = ("contacto_nombre", "contacto_correo", "contacto_telefono", "notas")


def _limpio(valor: str | None) -> str | None:
    return (valor or "").strip() or None


async def _leer(db: AsyncSession, actor: Actor, proveedores: list[Proveedor]) -> list[ProveedorRead]:
    ids = [p.id_proveedor for p in proveedores]
    if not ids:
        return []
    visibles = visibilidad.condicion(actor)
    contratos_q = select(
        ContratoProveedor.id_proveedor, func.count(), func.count().filter(Proyecto.estado_proyecto.not_in(CERRADOS)),
        func.coalesce(func.sum(ContratoProveedor.monto_total), 0),
    ).join(Proyecto, Proyecto.id_proyecto == ContratoProveedor.id_proyecto).where(ContratoProveedor.id_proveedor.in_(ids))
    pagado_q = (
        select(ContratoProveedor.id_proveedor, func.sum(PagoProveedor.monto))
        .join(PagoProveedor, PagoProveedor.id_contrato == ContratoProveedor.id_contrato)
        .join(Proyecto, Proyecto.id_proyecto == ContratoProveedor.id_proyecto)
        .where(ContratoProveedor.id_proveedor.in_(ids), PagoProveedor.fecha_pago.is_not(None))
    )
    if visibles is not None:
        contratos_q, pagado_q = contratos_q.where(visibles), pagado_q.where(visibles)
    contratos = {i: (n, abiertos, monto) for i, n, abiertos, monto in await db.execute(contratos_q.group_by(ContratoProveedor.id_proveedor))}
    pagado = dict((await db.execute(pagado_q.group_by(ContratoProveedor.id_proveedor))).all())
    recursos = dict((await db.execute(
        select(Usuario.id_proveedor, func.count())
        .where(Usuario.id_proveedor.in_(ids), Usuario.activo.is_(True)).group_by(Usuario.id_proveedor)
    )).all())
    return [
        ProveedorRead(
            id_proveedor=p.id_proveedor, nombre=p.nombre, contacto_nombre=p.contacto_nombre, contacto_correo=p.contacto_correo,
            contacto_telefono=p.contacto_telefono, notas=p.notas, activo=p.activo, fecha_creacion=p.fecha_creacion,
            contratos=contratos.get(p.id_proveedor, (0, 0, 0))[0], contratos_abiertos=contratos.get(p.id_proveedor, (0, 0, 0))[1],
            recursos_externos=recursos.get(p.id_proveedor, 0),
            monto_contratado=Decimal(contratos.get(p.id_proveedor, (0, 0, 0))[2]) if actor.ve_costos else None,
            monto_pagado=Decimal(pagado.get(p.id_proveedor) or 0) if actor.ve_costos else None,
        )
        for p in proveedores
    ]


async def _obtener(db: AsyncSession, id_proveedor: int) -> Proveedor:
    proveedor = await db.get(Proveedor, id_proveedor, populate_existing=True)
    if proveedor is None:
        raise NotFoundError(f"Proveedor con id {id_proveedor} no existe")
    return proveedor


async def existe(db: AsyncSession, id_proveedor: int) -> Proveedor:
    return await _obtener(db, id_proveedor)


async def exigir_activo(db: AsyncSession, id_proveedor: int) -> Proveedor:
    proveedor = await _obtener(db, id_proveedor)
    if not proveedor.activo:
        raise BusinessRuleError(f"El proveedor «{proveedor.nombre}» está inactivo")
    return proveedor


async def _nombre_libre(db: AsyncSession, nombre: str, excepto: int | None = None) -> None:
    stmt = select(Proveedor.id_proveedor).where(func.lower(Proveedor.nombre) == nombre.lower())
    if excepto is not None:
        stmt = stmt.where(Proveedor.id_proveedor != excepto)
    if await db.scalar(stmt) is not None:
        raise ConflictError(f"Ya existe el proveedor «{nombre}»")


async def listar(db: AsyncSession, actor: Actor, *, activo: bool | None = None) -> list[ProveedorRead]:
    stmt = select(Proveedor).order_by(func.lower(Proveedor.nombre))
    if activo is not None:
        stmt = stmt.where(Proveedor.activo.is_(activo))
    return await _leer(db, actor, list(await db.scalars(stmt)))


async def obtener(db: AsyncSession, actor: Actor, id_proveedor: int) -> ProveedorRead:
    return (await _leer(db, actor, [await _obtener(db, id_proveedor)]))[0]


async def crear(db: AsyncSession, actor: Actor, data: ProveedorIn) -> ProveedorRead:
    exigir(actor.gestiona_equipo, MSG_GESTION)
    nombre = data.nombre.strip()
    await _nombre_libre(db, nombre)
    proveedor = Proveedor(nombre=nombre, **{c: _limpio(getattr(data, c)) for c in CAMPOS_TEXTO})
    db.add(proveedor)
    await db.flush()
    auditoria_service.registrar(
        db, actor, entidad="proveedor", id_entidad=proveedor.id_proveedor, accion="alta", resumen=f"Alta del proveedor «{nombre}»",
    )
    await db.commit()
    return await obtener(db, actor, proveedor.id_proveedor)


async def actualizar(db: AsyncSession, actor: Actor, id_proveedor: int, data: ProveedorUpdate) -> ProveedorRead:
    exigir(actor.gestiona_equipo, MSG_GESTION)
    proveedor = await _obtener(db, id_proveedor)
    cambios = data.model_dump(exclude_unset=True)
    if "nombre" in cambios:
        if cambios["nombre"] is None:
            raise BusinessRuleError("nombre no puede ser nulo")
        cambios["nombre"] = cambios["nombre"].strip()
        await _nombre_libre(db, cambios["nombre"], excepto=id_proveedor)
    if "activo" in cambios and cambios["activo"] is None:
        raise BusinessRuleError("activo no puede ser nulo")
    antes = {c: getattr(proveedor, c) for c in cambios}
    for campo, valor in cambios.items():
        setattr(proveedor, campo, _limpio(valor) if campo in CAMPOS_TEXTO else valor)
    diff = auditoria_service.diferencias(antes, {c: getattr(proveedor, c) for c in cambios})
    if diff:
        auditoria_service.registrar(
            db, actor, entidad="proveedor", id_entidad=id_proveedor, accion="edicion",
            resumen=f"Cambios en el proveedor «{proveedor.nombre}»: {', '.join(diff)}", cambios=diff,
        )
    await db.commit()
    return await obtener(db, actor, id_proveedor)


async def eliminar(db: AsyncSession, actor: Actor, id_proveedor: int) -> None:
    exigir(actor.gestiona_equipo, MSG_GESTION)
    proveedor = await _obtener(db, id_proveedor)
    en_uso = await db.scalar(select(
        exists().where(ContratoProveedor.id_proveedor == id_proveedor)
        | exists().where(Tarea.id_proveedor == id_proveedor)
        | exists().where(Usuario.id_proveedor == id_proveedor)
    ))
    if en_uso:
        raise ConflictError(f"«{proveedor.nombre}» tiene contratos, tareas o recursos externos: desactívalo en lugar de eliminarlo")
    auditoria_service.registrar(
        db, actor, entidad="proveedor", id_entidad=id_proveedor, accion="baja", resumen=f"Eliminó el proveedor «{proveedor.nombre}»",
    )
    await db.delete(proveedor)
    await db.commit()
