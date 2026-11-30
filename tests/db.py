"""Pruebas contra la base local (la de `docker compose`): cada prueba corre dentro de una transacción que se revierte
al final, así que los `commit()` de los servicios no dejan nada guardado. Sin base disponible, la prueba se salta.

    @con_db
    async def test_algo(db): ...
"""
import asyncio
import functools
import os
from itertools import count

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.security import Actor
from app.models.demanda import SolicitudDemanda
from app.models.enums import Departamento, RolSistema, TipoRecurso
from app.models.organizacion import Area, Usuario

URL = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://petroil:petroil@localhost:5435/petroil")
_folio = count(1)


def con_db(prueba):
    @functools.wraps(prueba)
    def envoltura(*args, **kwargs):
        async def correr():
            engine = create_async_engine(URL)
            try:
                try:
                    conexion = await engine.connect()
                except OSError as e:
                    pytest.skip(f"Sin base de pruebas en {URL}: {e}")
                transaccion = await conexion.begin()
                db = AsyncSession(bind=conexion, join_transaction_mode="create_savepoint", expire_on_commit=False)
                try:
                    await prueba(db, *args, **kwargs)
                finally:
                    await db.close()
                    await transaccion.rollback()
                    await conexion.close()
            finally:
                await engine.dispose()

        asyncio.run(correr())

    # pytest no debe pedir `db` como fixture.
    del envoltura.__wrapped__
    return envoltura


async def nuevo_usuario(
    db: AsyncSession, rol: RolSistema = RolSistema.USUARIO, departamento: Departamento = Departamento.DESARROLLO_SOFTWARE,
    *, activo: bool = True, tipo_recurso: TipoRecurso = TipoRecurso.INTERNO,
) -> Usuario:
    n = next(_folio)
    u = Usuario(
        nombre=f"Prueba {n}", correo=f"prueba{n}-{os.getpid()}@pruebas.local", rol=rol.value,
        departamento=departamento.value, capacidad_horas_semanales=40, activo=activo, tipo_recurso=tipo_recurso.value,
    )
    db.add(u)
    await db.flush()
    return u


async def nueva_solicitud(
    db: AsyncSession, solicitante: Usuario, estado: str = "En Análisis", departamentos: list[str] | None = None,
) -> SolicitudDemanda:
    area = await db.scalar(select(Area).limit(1))
    s = SolicitudDemanda(
        id_usuario_solicitante=solicitante.id_usuario, id_empresa=area.id_empresa, id_area=area.id_area,
        titulo="Portal de prueba", descripcion_necesidad="Necesidad de prueba", estado_demanda=estado,
        departamentos=["Desarrollo de Software"] if departamentos is None else departamentos,
    )
    db.add(s)
    await db.flush()
    return s


def actor_de(u: Usuario) -> Actor:
    return Actor(
        id_usuario=u.id_usuario, nombre=u.nombre, correo=u.correo, rol=RolSistema(u.rol),
        departamento=Departamento(u.departamento) if u.departamento else None,
    )
