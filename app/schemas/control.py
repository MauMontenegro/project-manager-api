"""Esquemas del control PMO: horas, finanzas, pronóstico, líneas base, cambios, riesgos, estatus, valor, cierre y demanda."""
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import (
    CategoriaGasto, CategoriaRiesgo, CausaRaiz, Departamento, DepartamentoProyecto, EstadoCambio, EstadoDemanda,
    EstadoProyecto, EstadoRiesgo,
    EstrategiaRiesgo, PartidaPresupuesto, ResponsableOrigen, Semaforo, TipoCambio, TipoLeccion,
)

Dinero = Decimal
Puntaje = Field(default=None, ge=1, le=5)


# ---------- Registro de horas ----------
class RegistroHorasRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_registro: int
    id_tarea: int
    id_usuario: int
    fecha: date
    horas: Decimal
    nota: str | None


class FilaSemanaHoras(BaseModel):
    id_tarea: int
    titulo: str
    id_proyecto: int | None
    nombre_proyecto: str | None
    recurrente: bool
    soporte: bool = False
    estado: str
    horas_asignadas: Decimal
    horas_registradas: Decimal = Field(description="Total registrado en la tarea (todas las semanas)")
    fecha_inicio: date
    fecha_fin: date
    horas: dict[date, Decimal] = Field(description="Horas de esta semana por día")


class SemanaHoras(BaseModel):
    id_usuario: int
    semana: date = Field(description="Lunes de la semana")
    dias: list[date]
    filas: list[FilaSemanaHoras]
    total: Decimal
    capacidad: Decimal = Field(description="Capacidad semanal de la persona")


class DiaResumen(BaseModel):
    fecha: date
    horas: Decimal = Field(description="Registradas ese día")
    jornada: Decimal = Field(description="Horas de jornada del calendario laboral (0 si no es hábil)")


class TareaResumen(BaseModel):
    id_tarea: int
    titulo: str
    tipo: str = Field(description="Proyecto, Recurrente o Soporte")
    id_proyecto: int | None
    nombre_proyecto: str | None
    nombre_empresa: str | None = Field(description="Empresa atendida, en los soportes")
    estado: str
    horas: Decimal = Field(description="Registradas en el periodo")
    fecha_finalizacion: datetime | None
    finalizada_en_periodo: bool


class ResumenHoras(BaseModel):
    """Lo trabajado por una persona en un periodo: horas por día y por tarea, y las tareas que terminó."""

    id_usuario: int
    desde: date
    hasta: date
    total: Decimal
    capacidad: Decimal = Field(description="Capacidad de la persona en todo el periodo (prorrateada por jornada)")
    capacidad_a_hoy: Decimal = Field(description="Capacidad del periodo hasta hoy")
    dias: list[DiaResumen]
    tareas: list[TareaResumen] = Field(description="Con horas en el periodo o finalizadas en él; más horas primero")


class CeldaHoras(BaseModel):
    id_tarea: int
    fecha: date
    horas: Decimal = Field(ge=0, le=24, description="0 borra el registro del día")


class SemanaHorasIn(BaseModel):
    id_usuario: int | None = Field(default=None, description="Por omisión, quien registra")
    celdas: list[CeldaHoras] = Field(max_length=500)


# ---------- Presupuesto y gastos ----------
class PresupuestoIn(BaseModel):
    presupuesto_mano_obra: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    presupuesto_proveedores: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)
    presupuesto_otros: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=2)


class PartidaRead(BaseModel):
    partida: PartidaPresupuesto
    presupuesto: Decimal | None
    planeado: Decimal = Field(description="Costo planeado: horas × tarifa, contratos o gastos")
    ejercido: Decimal = Field(description="Costo real a hoy: horas registradas × tarifa, devengado de contratos o gastos")


class PresupuestoRead(BaseModel):
    id_proyecto: int
    presupuesto_mano_obra: Decimal | None
    presupuesto_proveedores: Decimal | None
    presupuesto_otros: Decimal | None
    presupuesto_total: Decimal | None
    incluye_subproyectos: bool = Field(description="Conjunto: suma el de sus subproyectos")
    partidas: list[PartidaRead]


class GastoIn(BaseModel):
    concepto: str = Field(min_length=1, max_length=200)
    categoria: CategoriaGasto
    monto: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    fecha: date
    pagado: bool = False
    nota: str | None = None


class GastoUpdate(BaseModel):
    concepto: str | None = Field(default=None, min_length=1, max_length=200)
    categoria: CategoriaGasto | None = None
    monto: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    fecha: date | None = None
    pagado: bool | None = None
    nota: str | None = None


class GastoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_gasto: int
    id_proyecto: int
    concepto: str
    categoria: CategoriaGasto
    monto: Decimal
    fecha: date
    pagado: bool
    nota: str | None


# ---------- Valor ganado y flujo de caja ----------
class PuntoCurva(BaseModel):
    fecha: date
    pv: Decimal
    ev: Decimal | None = Field(description="Solo hasta hoy")
    ac: Decimal | None = Field(description="Solo hasta hoy")


class ValorGanado(BaseModel):
    """Montos en pesos para Gerente y Administrador; para los demás, en % del presupuesto (`unidad`)."""

    unidad: Literal["$", "%"]
    con_presupuesto: bool = Field(description="BAC = presupuesto aprobado; si no hay, el costo planeado")
    bac: Decimal
    pv: Decimal
    ev: Decimal
    ac: Decimal
    cv: Decimal
    sv: Decimal
    cpi: Decimal | None
    spi: Decimal | None
    eac: Decimal | None
    etc: Decimal | None
    vac: Decimal | None
    tcpi: Decimal | None
    avance_real: Decimal
    avance_esperado: Decimal
    semaforo_costo: Semaforo | None
    semaforo_costo_motivo: str | None
    curva: list[PuntoCurva]


class MesFlujo(BaseModel):
    mes: str = Field(description="YYYY-MM")
    plan_mano_obra: Decimal
    plan_proveedores: Decimal
    plan_gastos: Decimal
    real_mano_obra: Decimal
    real_proveedores: Decimal
    real_gastos: Decimal
    plan_acumulado: Decimal
    real_acumulado: Decimal


class FlujoCaja(BaseModel):
    meses: list[MesFlujo]
    presupuesto_total: Decimal | None


# ---------- Pronóstico ----------
class TareaPronosticoRead(BaseModel):
    id_tarea: int
    id_proyecto: int
    titulo: str
    id_usuario: int
    estado: str
    inicio_plan: date
    fin_plan: date
    fin_base: date
    inicio_proyectado: date
    fin_proyectado: date
    holgura: int
    critica: bool
    atraso: int


class PronosticoRead(BaseModel):
    fecha_proyectada: date | None
    fecha_comprometida: date | None
    desfase_dias: int | None = Field(description="Días hábiles del fin proyectado vs. la fecha comprometida")
    ruta_critica: list[TareaPronosticoRead]
    tareas: list[TareaPronosticoRead] = Field(description="Abiertas, por fin proyectado")


# ---------- Líneas base y cambios ----------
class LineaBaseIn(BaseModel):
    motivo: str = Field(min_length=1, max_length=2000)
    actualizar_tareas: bool = Field(default=True, description="Las fechas vigentes de las tareas pasan a ser su línea base")


class LineaBaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_linea_base: int
    version: int
    fecha: datetime
    motivo: str
    registrado_por_nombre: str
    id_cambio: int | None
    fecha_inicio: date | None
    fecha_comprometida: date | None
    horas_planeadas: Decimal
    presupuesto_total: Decimal | None
    num_tareas: int


class LineasBase(BaseModel):
    versiones: list[LineaBaseRead]
    actual: LineaBaseRead | None = Field(description="El plan vigente, para comparar (sin guardar)")


class CambioIn(BaseModel):
    titulo: str = Field(min_length=1, max_length=200)
    descripcion: str = Field(min_length=1)
    justificacion: str | None = None
    tipo: TipoCambio
    impacto_dias: int = Field(default=0, ge=-365, le=365, description="Días hábiles que se mueve la fecha comprometida")
    impacto_horas: Decimal = Field(default=Decimal(0), ge=-100000, le=100000)
    impacto_monto: Decimal = Field(default=Decimal(0), ge=-1e12, le=1e12)
    partida: PartidaPresupuesto = PartidaPresupuesto.MANO_OBRA


class CambioUpdate(BaseModel):
    titulo: str | None = Field(default=None, min_length=1, max_length=200)
    descripcion: str | None = Field(default=None, min_length=1)
    justificacion: str | None = None
    tipo: TipoCambio | None = None
    impacto_dias: int | None = Field(default=None, ge=-365, le=365)
    impacto_horas: Decimal | None = Field(default=None, ge=-100000, le=100000)
    impacto_monto: Decimal | None = None
    partida: PartidaPresupuesto | None = None


class DecisionCambioIn(BaseModel):
    aprobar: bool
    comentario: str | None = Field(default=None, max_length=2000)


class CambioRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_cambio: int
    id_proyecto: int
    titulo: str
    descripcion: str
    justificacion: str | None
    tipo: TipoCambio
    impacto_dias: int
    impacto_horas: Decimal
    impacto_monto: Decimal | None = Field(description="Solo para Gerente y Administrador")
    partida: PartidaPresupuesto
    estado: EstadoCambio
    solicitante_nombre: str
    fecha_solicitud: datetime
    revisado_por_nombre: str | None
    fecha_revision: datetime | None
    comentario_revision: str | None


# ---------- Riesgos ----------
class RiesgoIn(BaseModel):
    titulo: str = Field(min_length=1, max_length=200)
    descripcion: str | None = None
    categoria: CategoriaRiesgo
    probabilidad: int = Field(ge=1, le=5)
    impacto: int = Field(ge=1, le=5)
    estrategia: EstrategiaRiesgo = EstrategiaRiesgo.MITIGAR
    plan_respuesta: str | None = None
    id_responsable: int | None = None
    fecha_revision: date | None = None


class RiesgoUpdate(BaseModel):
    titulo: str | None = Field(default=None, min_length=1, max_length=200)
    descripcion: str | None = None
    categoria: CategoriaRiesgo | None = None
    probabilidad: int | None = Field(default=None, ge=1, le=5)
    impacto: int | None = Field(default=None, ge=1, le=5)
    estrategia: EstrategiaRiesgo | None = None
    plan_respuesta: str | None = None
    id_responsable: int | None = None
    fecha_revision: date | None = None
    estado: Literal["Abierto", "Cerrado"] | None = Field(default=None, description="Materializar es una acción aparte")


class MaterializarIn(BaseModel):
    id_tarea: int | None = Field(default=None, description="Tarea que se pausa; sin ella, la pausa es del proyecto")
    causa_raiz: CausaRaiz
    responsable_origen: ResponsableOrigen
    descripcion: str | None = None


class RiesgoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_riesgo: int
    id_proyecto: int
    titulo: str
    descripcion: str | None
    categoria: CategoriaRiesgo
    probabilidad: int
    impacto: int
    severidad: int
    nivel: Literal["Alto", "Medio", "Bajo"]
    estrategia: EstrategiaRiesgo
    plan_respuesta: str | None
    id_responsable: int | None
    fecha_revision: date | None
    revision_vencida: bool
    estado: EstadoRiesgo
    id_bloqueo: int | None
    fecha_creacion: datetime
    fecha_cierre: date | None


# ---------- Estatus semanal ----------
class ReporteEstatusIn(BaseModel):
    semana: date | None = Field(default=None, description="Cualquier día de la semana; por omisión, la actual")
    semaforo_lider: Semaforo
    logros: str = Field(min_length=1)
    proximos_pasos: str = Field(min_length=1)
    decisiones_requeridas: str | None = None
    riesgos_problemas: str | None = None


class ReporteEstatusRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_reporte: int
    id_proyecto: int
    semana: date
    autor_nombre: str
    fecha: datetime
    semaforo_lider: Semaforo
    logros: str
    proximos_pasos: str
    decisiones_requeridas: str | None
    riesgos_problemas: str | None
    porcentaje_avance: Decimal
    semaforo: Semaforo
    semaforo_costo: Semaforo | None
    fecha_proyectada: date | None


# ---------- Business case, beneficios y cierre ----------
class BusinessCaseIn(BaseModel):
    ahorro_anual: Decimal = Field(default=Decimal(0), ge=0)
    costo_evitado_anual: Decimal = Field(default=Decimal(0), ge=0)
    ingreso_anual: Decimal = Field(default=Decimal(0), ge=0)
    costo_operacion_anual: Decimal = Field(default=Decimal(0), ge=0, description="Licencias, soporte… una vez en marcha")
    capacidad_liberada_horas: Decimal = Field(default=Decimal(0), ge=0, description="Horas al año")
    inversion: Decimal | None = Field(default=None, ge=0, description="Vacía: presupuesto total o costo planeado")
    horizonte_meses: int = Field(default=36, ge=1, le=240)
    beneficios_cualitativos: str | None = None
    supuestos: str | None = None


class EvaluacionFinanciera(BaseModel):
    inversion: Decimal
    inversion_origen: Literal["Capturada", "Presupuesto", "Costo planeado"]
    beneficio_anual_neto: Decimal
    beneficio_horizonte: Decimal
    roi: Decimal | None = Field(description="(beneficio en el horizonte − inversión) / inversión")
    payback_meses: Decimal | None
    relacion_beneficio_costo: Decimal | None


class BusinessCaseRead(BusinessCaseIn):
    id_proyecto: int
    definido: bool
    evaluacion: EvaluacionFinanciera | None


class BeneficioIn(BaseModel):
    periodo: date = Field(description="Cualquier día del mes")
    monto: Decimal = Field(max_digits=15, decimal_places=2)
    descripcion: str | None = None


class BeneficioRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_beneficio: int
    periodo: date
    monto: Decimal
    descripcion: str | None
    registrado_por_nombre: str


class Beneficios(BaseModel):
    registros: list[BeneficioRead]
    estimado_mensual: Decimal | None
    realizado_total: Decimal
    meses_medidos: int
    cumplimiento: Decimal | None = Field(description="Realizado / estimado de los meses medidos (%)")


class PuntoCierre(BaseModel):
    clave: str
    etiqueta: str
    cumplido: bool
    detalle: str


class CierreRead(BaseModel):
    puntos: list[PuntoCierre]
    listo: bool = Field(description="Todos los puntos cumplidos salvo la aceptación")
    fecha_aceptacion: date | None
    aceptado_por_nombre: str | None
    comentario: str | None


class AceptacionCierreIn(BaseModel):
    comentario: str | None = Field(default=None, max_length=2000)


class LeccionIn(BaseModel):
    tipo: TipoLeccion
    categoria: CategoriaRiesgo
    descripcion: str = Field(min_length=1)
    recomendacion: str | None = None


class LeccionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_leccion: int
    id_proyecto: int
    tipo: TipoLeccion
    categoria: CategoriaRiesgo
    descripcion: str
    recomendacion: str | None
    autor_nombre: str
    fecha: datetime


# ---------- Demanda y portafolio ----------
class TipoProyectoIn(BaseModel):
    nombre: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TipoProyectoRead(TipoProyectoIn):
    model_config = ConfigDict(from_attributes=True)

    id_tipo_proyecto: int
    solicitudes: int = Field(default=0, description="Solicitudes que lo usan; con alguna no se elimina")


class SolicitudIn(BaseModel):
    titulo: str = Field(min_length=1, max_length=200)
    descripcion_necesidad: str = Field(min_length=1)
    id_empresa: int
    id_area: int
    departamentos: list[DepartamentoProyecto] = Field(default_factory=list, description="Departamentos DTI que la atenderían")
    horas_estimadas: Decimal | None = Field(default=None, ge=0, description="Total entre todos sus departamentos")
    fecha_deseada: date | None = None
    beneficio_anual_estimado: Decimal | None = Field(default=None, ge=0)
    valor_negocio: int | None = Puntaje
    urgencia: int | None = Puntaje
    riesgo_no_hacer: int | None = Puntaje
    alineacion_estrategica: int | None = Puntaje
    notas_analisis: str | None = None


class SolicitudUpdate(BaseModel):
    titulo: str | None = Field(default=None, min_length=1, max_length=200)
    descripcion_necesidad: str | None = Field(default=None, min_length=1)
    id_empresa: int | None = None
    id_area: int | None = None
    departamentos: list[DepartamentoProyecto] | None = None
    id_tipo_proyecto: int | None = None
    horas_estimadas: Decimal | None = Field(default=None, ge=0)
    fecha_deseada: date | None = None
    beneficio_anual_estimado: Decimal | None = Field(default=None, ge=0)
    valor_negocio: int | None = Puntaje
    urgencia: int | None = Puntaje
    riesgo_no_hacer: int | None = Puntaje
    alineacion_estrategica: int | None = Puntaje
    notas_analisis: str | None = None
    estado_demanda: EstadoDemanda | None = None

    @model_validator(mode="after")
    def sin_en_ejecucion(self) -> "SolicitudUpdate":
        if self.estado_demanda == EstadoDemanda.EN_EJECUCION:
            raise ValueError("«En Ejecución» se asigna al crear un proyecto desde la solicitud")
        if self.estado_demanda == EstadoDemanda.APROBADA:
            raise ValueError("«Aprobada» se asigna al aprobarla con su encargado")
        if self.estado_demanda == EstadoDemanda.RETIRADA:
            raise ValueError("Solo quien registró la solicitud la retira")
        if self.estado_demanda in (EstadoDemanda.BORRADOR, EstadoDemanda.SOLICITADO):
            raise ValueError("Una solicitud enviada no vuelve a borrador ni a sin revisar")
        return self


class SolicitudRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_solicitud: int
    titulo: str
    descripcion_necesidad: str
    id_usuario_solicitante: int
    id_empresa: int
    id_area: int
    departamentos: list[DepartamentoProyecto]
    id_tipo_proyecto: int | None
    horas_estimadas: Decimal | None
    fecha_deseada: date | None
    beneficio_anual_estimado: Decimal | None
    valor_negocio: int | None
    urgencia: int | None
    riesgo_no_hacer: int | None
    alineacion_estrategica: int | None
    puntaje: Decimal | None = Field(description="0–100; nulo si falta algún criterio")
    faltantes_analisis: list[str] = Field(description="Lo que falta capturar para poder aprobarla; vacío si está completa o ya se resolvió")
    notas_analisis: str | None
    estado_demanda: EstadoDemanda
    id_encargado: int | None = Field(description="Quien arma el proyecto y queda como su líder; se nombra al aprobarla")
    fecha_solicitud: datetime
    departamento_solicitante: Departamento | None = Field(description="Departamento de la DTI de quien la registró")
    dias_espera: int | None = Field(description="Días hábiles desde su registro, mientras no se resuelve")
    id_proyecto: int | None
    estado_proyecto: EstadoProyecto | None = None
    avance_proyecto: Decimal | None = None


class AprobarSolicitudIn(BaseModel):
    id_encargado: int = Field(description="Persona que recibe el aviso, arma el proyecto y queda como su líder")


class MesCapacidad(BaseModel):
    mes: str
    capacidad: Decimal = Field(description="Horas planificables del equipo del departamento (sin ausencias)")
    comprometido: Decimal = Field(description="Horas de tareas abiertas de proyectos")
    demanda: Decimal = Field(description="Horas estimadas de solicitudes priorizadas, esperando capacidad o planeadas")


class CapacidadDepartamento(BaseModel):
    departamento: DepartamentoProyecto
    personas: int
    meses: list[MesCapacidad]
