from enum import StrEnum

from sqlalchemy import CheckConstraint


class Departamento(StrEnum):
    """Áreas de la DTI a las que puede pertenecer una persona del Equipo."""

    DIRECCION = "Dirección"
    INFRAESTRUCTURA = "Infraestructura"
    PROCESOS = "Procesos"
    DESARROLLO_SOFTWARE = "Desarrollo de Software"


class DepartamentoProyecto(StrEnum):
    """Departamentos que tienen su propio espacio de proyectos (todos menos Dirección)."""

    INFRAESTRUCTURA = "Infraestructura"
    PROCESOS = "Procesos"
    DESARROLLO_SOFTWARE = "Desarrollo de Software"


class AmbitoPlantilla(StrEnum):
    """De quién es una plantilla de proyecto: de un departamento o «General» (la del proyecto conjunto)."""

    INFRAESTRUCTURA = "Infraestructura"
    PROCESOS = "Procesos"
    DESARROLLO_SOFTWARE = "Desarrollo de Software"
    GENERAL = "General"


class TipoRecurso(StrEnum):
    INTERNO = "Interno"
    EXTERNO = "Externo"
    ACTIVO = "Activo"


class RolSistema(StrEnum):
    """Rol de acceso: Administrador ve y gestiona todo, y es el único que otorga roles y administra cuentas;
    Director, todo lo demás (toda la DTI y su configuración); Gerente, su departamento (personas, proyectos y
    configuración); Usuario, consulta y trabaja sus propias tareas. Liderar no es un rol: quien es líder de un
    proyecto (`proyecto.lider_id`) lo gestiona."""

    ADMINISTRADOR = "Administrador"
    DIRECTOR = "Director"
    GERENTE = "Gerente"
    USUARIO = "Usuario"


class NivelSkill(StrEnum):
    BASICO = "Básico"
    INTERMEDIO = "Intermedio"
    EXPERTO = "Experto"


class TipoAusencia(StrEnum):
    VACACIONES = "Vacaciones"
    PERMISO = "Permiso"
    INCAPACIDAD = "Incapacidad"
    CAPACITACION = "Capacitación"
    OTRO = "Otro"


class EstadoDemanda(StrEnum):
    # Solo la ve quien la registró hasta que la envía.
    BORRADOR = "Borrador"
    # Enviada y ningún evaluador la ha abierto.
    SOLICITADO = "Solicitado"
    # Un Gerente, el Director o un Administrador la abrió (o se reabrió tras rechazarla). Nadie lo asigna a mano.
    EN_ANALISIS = "En Análisis"
    # Aprobada con su encargado; el proyecto aún no existe: lo arma el encargado (o un evaluador). «Por armar».
    APROBADA = "Aprobada"
    # Ya tiene proyecto.
    EN_EJECUCION = "En Ejecución"
    RECHAZADO = "Rechazado"
    # El solicitante la retiró antes de que la tomaran.
    RETIRADA = "Retirada"


class TipoAvisoSolicitud(StrEnum):
    """Aviso a un evaluador de que hay algo por evaluar, al solicitante de cómo se resolvió lo suyo, o al encargado
    de que le toca armar el proyecto."""

    EVALUAR = "Evaluar"
    APROBADA = "Aprobada"
    RECHAZADA = "Rechazada"
    ASIGNADA = "Asignada"


class EstadoProyecto(StrEnum):
    """Estatus ("salud") del proyecto en su etapa actual. Las etapas usan los mismos valores."""

    SIN_ATENDER = "Sin atender"
    EN_CURSO = "En curso"
    EN_REVISION = "En Revisión"
    PAUSADO = "Pausado"
    CANCELADO = "Cancelado"
    FINALIZADO = "Finalizado"


EstadoEtapa = EstadoProyecto


class Semaforo(StrEnum):
    VERDE = "Verde"
    AMARILLO = "Amarillo"
    ROJO = "Rojo"


class NombreEtapa(StrEnum):
    """Macro-etapas por defecto: plantilla inicial de las etapas de cada departamento."""

    ANALISIS = "Análisis y Viabilidad"
    DISENO = "Diseño y Planificación"
    CONSTRUCCION = "Construcción y Ejecución"
    PRUEBAS = "Pruebas y Validación"
    DESPLIEGUE = "Despliegue y Cierre"


class EstadoTarea(StrEnum):
    """Columnas del kanban. Para el avance: pendiente 0 %, iniciada 50 %, finalizada 100 % (regla 0-50-100)."""

    PENDIENTE = "Pendiente"
    EN_PROGRESO = "En progreso"
    EN_REVISION = "En revisión"
    FINALIZADO = "Finalizado"


class Frecuencia(StrEnum):
    """Periodicidad de una tarea recurrente: genera una tarea por día laborable, semana o mes."""

    DIARIA = "Diaria"
    SEMANAL = "Semanal"
    MENSUAL = "Mensual"


class EstadoDocumento(StrEnum):
    """Pendiente mientras el navegador sube el archivo; Activo al confirmarlo; Eliminado se conserva como rastro."""

    PENDIENTE = "Pendiente"
    ACTIVO = "Activo"
    ELIMINADO = "Eliminado"


class EstadoHito(StrEnum):
    """Pendiente → Entregado → Aprobado o Rechazado (vuelve a entregarse). El atraso se calcula por fecha."""

    PENDIENTE = "Pendiente"
    ENTREGADO = "Entregado"
    APROBADO = "Aprobado"
    RECHAZADO = "Rechazado"


class TipoHito(StrEnum):
    """Hito: punto de control con fecha. Entregable: producto concreto que valida el Product Owner."""

    HITO = "Hito"
    ENTREGABLE = "Entregable"


class EstadoPago(StrEnum):
    """Pago de un contrato de proveedor. Se calcula: `Pagado` si tiene fecha de pago; `Liberado` si no depende de un
    entregable o este ya se aprobó; si no, `Programado`."""

    PROGRAMADO = "Programado"
    LIBERADO = "Liberado"
    PAGADO = "Pagado"


class CausaRaiz(StrEnum):
    CAMBIO_PRIORIDAD = "Cambio de Prioridad"
    DEPENDENCIA_EXTERNA = "Dependencia Externa"
    FALTA_INFORMACION = "Falta de Información"
    RECURSO_REASIGNADO = "Recurso Reasignado"
    INCIDENTE_OPERATIVO = "Incidente Operativo"
    CAMBIO_ALCANCE = "Cambio de Alcance"
    RETRABAJO = "Retrabajo"
    ESPERA_CLIENTE = "Espera del Cliente"
    DECISION_PENDIENTE = "Decisión Pendiente"
    # La registra el sistema: la tarea llegó a su fecha de inicio con dependencias sin terminar.
    DEPENDENCIA_INTERNA = "Dependencia Interna"


class ResponsableOrigen(StrEnum):
    DTI = "DTI"
    CLIENTE = "Cliente"
    TERCERO = "Tercero"


class NivelImpacto(StrEnum):
    ALTO = "Alto"
    MEDIO = "Medio"
    BAJO = "Bajo"


class CategoriaGasto(StrEnum):
    LICENCIAS = "Licencias"
    INFRAESTRUCTURA = "Infraestructura"
    SERVICIOS = "Servicios"
    OTRO = "Otro"


class PartidaPresupuesto(StrEnum):
    MANO_OBRA = "Mano de obra"
    PROVEEDORES = "Proveedores"
    OTROS = "Otros"


class TipoCambio(StrEnum):
    ALCANCE = "Alcance"
    PLAZO = "Plazo"
    COSTO = "Costo"
    RECURSOS = "Recursos"


class EstadoCambio(StrEnum):
    PROPUESTA = "Propuesta"
    APROBADA = "Aprobada"
    RECHAZADA = "Rechazada"


class CategoriaRiesgo(StrEnum):
    ALCANCE = "Alcance"
    PLAZO = "Plazo"
    COSTO = "Costo"
    CALIDAD = "Calidad"
    PROVEEDOR = "Proveedor"
    TECNOLOGIA = "Tecnología"
    ORGANIZACIONAL = "Organizacional"


class EstrategiaRiesgo(StrEnum):
    EVITAR = "Evitar"
    MITIGAR = "Mitigar"
    TRANSFERIR = "Transferir"
    ACEPTAR = "Aceptar"


class EstadoRiesgo(StrEnum):
    ABIERTO = "Abierto"
    MATERIALIZADO = "Materializado"
    CERRADO = "Cerrado"


class TipoLeccion(StrEnum):
    ACIERTO = "Acierto"
    MEJORA = "Mejora"


def in_check(column: str, enum: type[StrEnum], name: str) -> CheckConstraint:
    """CHECK (columna IN (...)) con los valores del enum."""
    values = ", ".join(f"'{member.value}'" for member in enum)
    return CheckConstraint(f"{column} IN ({values})", name=name)
