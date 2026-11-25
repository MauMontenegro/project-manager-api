"""Da de alta (o vuelve Administrador) a una persona desde la terminal: arranque en una base vacía o si nadie más
puede administrar.

    docker compose exec api python -m app.cli.alta_admin correo@petroil.com.mx "Nombre Apellido"

Si no hay nadie con ese correo, la registra como Administrador de Dirección; si ya existe, le da el rol. Entra con su
cuenta corporativa (Auth0): queda ligada en su primer acceso. Su puesto y demás datos se completan después en la app.
"""
import asyncio
import sys
from decimal import Decimal

from sqlalchemy import func, select

import app.models  # noqa: F401  (registra todos los modelos)
from app.core.database import AsyncSessionLocal
from app.models.enums import Departamento, RolSistema
from app.models.equipo import Bitacora
from app.models.organizacion import Usuario


async def main(correo: str, nombre: str) -> None:
    async with AsyncSessionLocal() as db:
        usuario = await db.scalar(select(Usuario).where(func.lower(Usuario.correo) == correo.lower()))
        if usuario is None:
            usuario = Usuario(
                nombre=nombre, correo=correo.lower(), rol=RolSistema.ADMINISTRADOR.value,
                departamento=Departamento.DIRECCION.value, capacidad_horas_semanales=Decimal(40),
            )
            db.add(usuario)
            await db.flush()
            resumen = f"Dio de alta a {nombre} como Administrador"
        elif not usuario.activo:
            sys.exit(f"{usuario.nombre} ({correo}) está inactivo; reactívalo antes")
        else:
            usuario.rol = RolSistema.ADMINISTRADOR.value
            resumen = f"Hizo Administrador a {usuario.nombre}"
        db.add(Bitacora(
            id_actor=None, actor_nombre="Consola del servidor", entidad="usuario", id_entidad=usuario.id_usuario,
            id_usuario_afectado=usuario.id_usuario, accion="rol", resumen=resumen,
        ))
        await db.commit()
        print(f"{resumen} ({usuario.correo}). Entra con su cuenta corporativa de Petroil.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], sys.argv[2]))
