from app.models.calendario_google import ConexionCalendario
from app.models.configuracion import ConfiguracionLaboral
from app.models.control import (
    BeneficioRealizado, CambioFechaProyecto, GastoProyecto, LeccionAprendida, LineaBaseProyecto, RegistroHoras, ReporteEstatus, Riesgo, SolicitudCambio,
)
from app.models.demanda import AvisoSolicitud, SolicitudDemanda, TipoProyecto
from app.models.departamento import Etiqueta, PlantillaEtapa, PlantillaProyecto
from app.models.documento import Documento
from app.models.equipo import Ausencia, Bitacora, Skill, UsuarioSkill
from app.models.equipo_trabajo import EquipoTrabajo
from app.models.ia import PromptIA
from app.models.operacion import (
    BloqueoInterrupcion, ComentarioTarea, EtapaProyecto, HitoEntregable, Mencion, ReprogramacionTarea,
    Tarea, TareaDependencia,
)
from app.models.organizacion import Area, Empresa, Puesto, Usuario
from app.models.proveedor import ContratoProveedor, PagoProveedor, Proveedor
from app.models.proyecto import BusinessCase, NotaProyecto, Proyecto
from app.models.recurrente import TareaRecurrente
from app.models.reporte import CanalChat, DashboardReporte, EnvioReporte, InformeReporte
from app.models.tablas_uniones import AsignacionRecurso, ProyectoEmpresaImpactada

__all__ = [
    "Area",
    "AvisoSolicitud",
    "BeneficioRealizado",
    "GastoProyecto",
    "LeccionAprendida",
    "LineaBaseProyecto",
    "RegistroHoras",
    "ReporteEstatus",
    "Riesgo",
    "SolicitudCambio",
    "CambioFechaProyecto",
    "AsignacionRecurso",
    "Ausencia",
    "Bitacora",
    "BloqueoInterrupcion",
    "BusinessCase",
    "CanalChat",
    "ComentarioTarea",
    "ConexionCalendario",
    "ConfiguracionLaboral",
    "Documento",
    "ContratoProveedor",
    "DashboardReporte",
    "Empresa",
    "EnvioReporte",
    "EquipoTrabajo",
    "EtapaProyecto",
    "Etiqueta",
    "HitoEntregable",
    "InformeReporte",
    "Mencion",
    "NotaProyecto",
    "PagoProveedor",
    "PlantillaEtapa",
    "PlantillaProyecto",
    "Proveedor",
    "PromptIA",
    "Proyecto",
    "Puesto",
    "ProyectoEmpresaImpactada",
    "ReprogramacionTarea",
    "Skill",
    "SolicitudDemanda",
    "TipoProyecto",
    "Tarea",
    "TareaDependencia",
    "TareaRecurrente",
    "Usuario",
    "UsuarioSkill",
]
