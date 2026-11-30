"""Ciclo de vida de los proyectos.

Cada departamento configura sus etapas (nombre y orden) en `plantilla_etapa`; al crear
un proyecto se copian a sus `etapa_proyecto`, así que cambiar la plantilla no afecta a los proyectos en curso.
Las cinco macro-etapas de aquí son la plantilla inicial de cada departamento.

Cada etapa pesa en el avance según sus horas estimadas (ver services/ponderacion). El avance lo calcula
avance_service a partir de las tareas de cada etapa.
"""
from dataclasses import dataclass

from app.models.enums import EstadoProyecto as E
from app.models.enums import NombreEtapa


@dataclass(frozen=True)
class MacroEtapa:
    orden: int
    nombre: NombreEtapa
    descripcion: str


MACRO_ETAPAS: tuple[MacroEtapa, ...] = (
    MacroEtapa(1, NombreEtapa.ANALISIS, 'Se define el "Qué": levantamientos, requerimientos, viabilidad.'),
    MacroEtapa(2, NombreEtapa.DISENO, 'Se define el "Cómo": arquitectura, cronogramas, flujos To-Be.'),
    MacroEtapa(3, NombreEtapa.CONSTRUCCION, "Se construye: programar, instalar hardware, redactar manuales."),
    MacroEtapa(4, NombreEtapa.PRUEBAS, "Se valida: QA, UAT, pruebas de estrés, simulaciones."),
    MacroEtapa(5, NombreEtapa.DESPLIEGUE, "Se lanza y finaliza: Go-Live, encendido, capacitación, cierre."),
)

# Plantilla inicial del ámbito «General»: fases del proyecto conjunto, que su líder avanza a mano (el estatus y el
# avance se consolidan de los subproyectos, así que sus etapas solo admiten los estatus fijos).
FASES_CONJUNTO: tuple[tuple[str, str], ...] = (
    ("Inicio", "Se autoriza el proyecto: objetivo, áreas participantes, Product Owner y business case."),
    ("Planeación", "Plan integrado: alcance por área, cronograma, dependencias entre áreas, presupuesto y riesgos."),
    ("Ejecución", "Las áreas ejecutan sus subproyectos; se coordinan dependencias y se reporta el estatus."),
    ("Integración y pruebas", "Se integran los entregables de las áreas y se validan de punta a punta con el usuario."),
    ("Cierre", "Arranque en producción, aceptación del Product Owner, lecciones aprendidas y cierre."),
)

# Estatus definitivos: el proyecto ya no admite cambios de ciclo ni nuevas asignaciones.
ESTADOS_FINALES = frozenset({E.FINALIZADO, E.CANCELADO})

# Se permiten en cualquier etapa de un proyecto de departamento (no se configuran por etapa). `En curso` siempre se
# permite (al avanzar de etapa el proyecto entra `En curso`), `Sin atender` solo en la primera y `Finalizado` solo en
# la última. Las etapas de un conjunto solo llevan los fijos: su estatus se consolida de los subproyectos.
ESTADOS_OPCIONALES = (E.EN_REVISION, E.PAUSADO, E.CANCELADO)
MAX_ETAPAS = 12


def estados_etapa(orden: int, total: int, *, conjunto: bool = False) -> list[str]:
    """Estatus permitidos de la etapa `orden` (1..total), en el orden del enum."""
    elegidos = {E.EN_CURSO} if conjunto else {E.EN_CURSO, *ESTADOS_OPCIONALES}
    if orden == 1:
        elegidos.add(E.SIN_ATENDER)
    if orden == total:
        elegidos.add(E.FINALIZADO)
    return [e.value for e in E if e in elegidos]
