from fastapi import APIRouter, Depends

from app.api.v1.endpoints import (
    asistente, auth, bloqueos, calendario_google, calendario_proyectos, catalogos, colaboracion, configuracion, contratos, control, departamentos, documentos, envios, equipo,
    equipos_trabajo, historial, hitos, ia, portafolio, proveedores, proyectos, recurrentes, reportes, tareas, usuarios,
)
from app.core.security import get_actor

# Toda la API exige sesión; las reglas por rol se aplican en los servicios.
api_router = APIRouter(dependencies=[Depends(get_actor)])
api_router.include_router(auth.router)
api_router.include_router(asistente.router)
api_router.include_router(ia.router)
api_router.include_router(catalogos.router)
api_router.include_router(usuarios.router)
api_router.include_router(equipo.router)
api_router.include_router(equipos_trabajo.router)
api_router.include_router(proyectos.router)
api_router.include_router(hitos.router)
api_router.include_router(historial.router)
api_router.include_router(documentos.router)
api_router.include_router(contratos.router)
api_router.include_router(control.router)
api_router.include_router(portafolio.router)
api_router.include_router(calendario_proyectos.router)
api_router.include_router(proveedores.router)
api_router.include_router(bloqueos.router)
api_router.include_router(tareas.router)
api_router.include_router(recurrentes.router)
api_router.include_router(configuracion.router)
api_router.include_router(departamentos.router)
api_router.include_router(colaboracion.router)
api_router.include_router(reportes.router)
api_router.include_router(envios.router)
api_router.include_router(calendario_google.router)

# Sin sesión: solo el inicio de sesión.
public_router = APIRouter()
public_router.include_router(auth.publico)
public_router.include_router(envios.publico)
public_router.include_router(reportes.publico)
public_router.include_router(calendario_google.publico)
public_router.include_router(documentos.publico)
