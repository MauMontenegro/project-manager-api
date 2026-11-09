from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

CapaCalendario = Literal["hito", "etapa", "tarea", "bloqueo", "pago", "ausencia", "riesgo"]


class EventoCalendario(BaseModel):
    """Una fecha relevante del portafolio. Las de proyectos (inicio, entrega, fin estimado, cierre) las arma la app con
    el portafolio que ya tiene; aquí van las de lo que cuelga de ellos."""

    capa: CapaCalendario
    id: int = Field(description="Id del registro en su capa (hito, etapa, tarea, bloqueo, pago, ausencia o riesgo)")
    id_proyecto: int | None = Field(description="Nulo en ausencias (son de una persona)")
    titulo: str
    desde: date
    hasta: date = Field(description="Igual a `desde`, salvo en ausencias (un rango)")
    estado: str | None = None
    detalle: str | None = None
    persona: str | None = Field(default=None, description="Responsable, proveedor o persona ausente")
    vencido: bool = Field(default=False, description="La fecha ya pasó y sigue sin cumplirse")
