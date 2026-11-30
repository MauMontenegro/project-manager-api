from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.models.enums import DepartamentoProyecto, EstadoEtapa, EstadoProyecto, NivelImpacto, Semaforo
from app.schemas.departamento import EtiquetaRead


CAMPOS_PRODUCT_OWNER = ("product_owner_id", "product_owner_nombre", "product_owner_correo", "product_owner_id_area")


class ProyectoBase(BaseModel):
    nombre_proyecto: str = Field(min_length=1, max_length=200)
    # Product Owner: valida los resultados (funge como cliente). Una persona del sistema o una externa.
    product_owner_id: int | None = Field(default=None, description="Persona del sistema; excluye los datos de externo")
    product_owner_nombre: str | None = Field(default=None, max_length=150, description="Product Owner externo (sin cuenta)")
    product_owner_correo: EmailStr | None = Field(default=None, max_length=150)
    product_owner_id_area: int | None = Field(default=None, description="Área de la empresa que representa (externo)")
    objetivo: str = Field(min_length=1)
    # Opcionales al crear: suelen definirse ya iniciado el análisis ("" = sin definir).
    problema_oportunidad: str = ""
    alcance: str = ""
    fuera_de_alcance: str = ""
    fecha_tentativa: date | None = None
    fecha_comprometida: date | None = None
    horas_presupuestadas: Decimal | None = Field(
        default=None, ge=0, max_digits=10, decimal_places=2,
        description="Con valor: presupuesto fijado a mano. Nulo u omitido: se calcula con el calendario laboral.",
    )


class EmpresaImpactadaIn(BaseModel):
    id_empresa: int
    id_area: int = Field(description="Área de la empresa impactada; debe pertenecer a esa empresa")
    nivel_impacto: NivelImpacto
    notas_impacto: str | None = None


class EmpresaImpactadaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_empresa: int
    id_area: int | None
    nivel_impacto: NivelImpacto
    notas_impacto: str | None


def _validar_product_owner(m: BaseModel) -> None:
    if m.product_owner_nombre is not None and not m.product_owner_nombre.strip():
        m.product_owner_nombre = None
    externo = (m.product_owner_nombre, m.product_owner_correo, m.product_owner_id_area)
    if m.product_owner_id is not None and any(v is not None for v in externo):
        raise ValueError("El Product Owner es una persona del sistema o una externa, no ambas")
    if m.product_owner_nombre is None and any(v is not None for v in externo):
        raise ValueError("Indica el nombre del Product Owner externo")


def _sin_empresas_repetidas(empresas: list[EmpresaImpactadaIn] | None) -> None:
    """Una empresa puede venir varias veces, con áreas distintas."""
    pares = [(e.id_empresa, e.id_area) for e in empresas or []]
    if len(pares) != len(set(pares)):
        raise ValueError("empresas_impactadas repite la misma área de una empresa")


class SubproyectoIn(BaseModel):
    departamento: DepartamentoProyecto
    lider_id: int
    id_plantilla: int | None = Field(default=None, description="Plantilla de fases del departamento; por omisión, la base")


class ProyectoCreate(ProyectoBase):
    """Proyecto de un departamento, o conjunto (`es_conjunto`) con un subproyecto por departamento
    participante. Las fechas y el presupuesto de un conjunto se copian a sus subproyectos."""

    lider_id: int
    departamento: DepartamentoProyecto | None = Field(default=None, description="Obligatorio salvo en un conjunto")
    es_conjunto: bool = False
    subproyectos: list[SubproyectoIn] = Field(default_factory=list, description="Solo en un conjunto; mínimo dos")
    id_plantilla: int | None = Field(
        default=None,
        description="Plantilla de fases: la de su departamento en un proyecto normal, o una «General» en un conjunto (cada"
                    " subproyecto elige la suya). Por omisión, la base.",
    )
    etiquetas: list[int] = Field(default_factory=list, description="Ids de etiquetas de sus departamentos")
    id_equipo_trabajo: int | None = Field(default=None, description="Equipo de trabajo (opcional); los subproyectos lo heredan")
    id_solicitud: int | None = Field(default=None, description="Obligatorio: la solicitud que se aprueba")
    empresas_impactadas: list[EmpresaImpactadaIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def validar(self) -> "ProyectoCreate":
        _sin_empresas_repetidas(self.empresas_impactadas)
        _validar_product_owner(self)
        if self.es_conjunto:
            if self.departamento is not None:
                raise ValueError("Un proyecto conjunto no pertenece a un departamento: indica sus subproyectos")
            deptos = [s.departamento for s in self.subproyectos]
            if len(set(deptos)) < 2 or len(deptos) != len(set(deptos)):
                raise ValueError("Un proyecto conjunto necesita al menos dos departamentos distintos")
        else:
            if self.departamento is None:
                raise ValueError("Indica el departamento del proyecto")
            if self.subproyectos:
                raise ValueError("Solo un proyecto conjunto tiene subproyectos")
        return self


class ProyectoUpdate(BaseModel):
    """El ciclo se modifica solo mediante `PATCH /proyectos/{id}/estado`; el semáforo es calculado."""

    nombre_proyecto: str | None = Field(default=None, min_length=1, max_length=200)
    problema_oportunidad: str | None = Field(default=None, description='"" lo deja sin definir')
    objetivo: str | None = Field(default=None, min_length=1)
    alcance: str | None = Field(default=None, description='"" lo deja sin definir')
    fuera_de_alcance: str | None = Field(default=None, description='"" lo deja sin definir')
    fecha_tentativa: date | None = None
    fecha_comprometida: date | None = None
    horas_presupuestadas: Decimal | None = Field(
        default=None, ge=0, max_digits=10, decimal_places=2,
        description="Con valor: lo fija a mano. `null`: vuelve al cálculo automático.",
    )
    lider_id: int | None = None
    product_owner_id: int | None = Field(
        default=None, description="Si se envía alguno de los cuatro campos del Product Owner, se reemplazan los cuatro."
    )
    product_owner_nombre: str | None = Field(default=None, max_length=150)
    product_owner_correo: EmailStr | None = Field(default=None, max_length=150)
    product_owner_id_area: int | None = None
    departamento: DepartamentoProyecto | None = Field(
        default=None, description="Solo proyectos normales: lo mueve a otro espacio (conserva sus etapas)."
    )
    etiquetas: list[int] | None = Field(default=None, description="Si se envía, reemplaza la lista completa.")
    id_equipo_trabajo: int | None = Field(
        default=None, description="`null` lo deja sin equipo. En un conjunto se aplica a sus subproyectos; un subproyecto no lo cambia."
    )
    empresas_impactadas: list[EmpresaImpactadaIn] | None = Field(
        default=None, description="Si se envía, reemplaza la lista completa (`[]` las quita todas)."
    )
    motivo_fechas: str | None = Field(
        default=None, max_length=2000,
        description="Por qué cambian la fecha tentativa o la comprometida; queda en el historial. Obligatorio al mover una comprometida que ya tenía valor.",
    )

    @model_validator(mode="after")
    def validar_empresas_unicas(self) -> "ProyectoUpdate":
        _sin_empresas_repetidas(self.empresas_impactadas)
        _validar_product_owner(self)
        return self


class ProyectoCambioEstado(BaseModel):
    """Mueve el proyecto en su ciclo de vida. El avance no se envía: lo calculan las tareas. En un conjunto solo se
    mueve la etapa (su estatus se consolida de los subproyectos)."""

    etapa_actual: str | None = Field(default=None, description="Nombre de una de las etapas del proyecto")
    estado_proyecto: EstadoProyecto | None = None
    fecha_real_cierre: date | None = Field(
        default=None, description="Solo aplica al pasar a 'Completado'; por defecto la fecha actual."
    )

    @model_validator(mode="after")
    def validar_cambio(self) -> "ProyectoCambioEstado":
        if self.etapa_actual is None and self.estado_proyecto is None:
            raise ValueError("Envía al menos etapa_actual o estado_proyecto")
        return self


class SubproyectoRead(ProyectoBase):
    model_config = ConfigDict(from_attributes=True)

    id_proyecto: int
    id_solicitud: int | None
    lider_id: int
    departamento: DepartamentoProyecto | None
    es_conjunto: bool
    id_proyecto_padre: int | None
    id_equipo_trabajo: int | None
    id_plantilla_proyecto: int | None = None
    etapa_actual: str | None
    estado_proyecto: EstadoProyecto
    porcentaje_avance: Decimal
    fecha_registro: date
    fecha_inicio: date | None
    fecha_real_cierre: date | None
    horas_presupuestadas_manual: bool
    semaforo: Semaforo
    semaforo_motivo: str | None
    semaforo_costo: Semaforo | None = None
    semaforo_costo_motivo: str | None = None
    fecha_proyectada: date | None = None
    fecha_inicio_tareas: date | None = Field(
        default=None, description="Inicio de la primera tarea (en un conjunto, de toda su familia); nulo sin tareas"
    )
    fecha_plan_inicial: date | None = Field(
        default=None, description="Fin de la última tarea en la primera versión del plan (línea base v1); sin ella, del plan actual"
    )
    plan_fijado: bool = Field(default=False, description="Falso: aún no hay línea base y el plan inicial es provisional")
    fecha_fin_esperada: date | None = Field(default=None, description="Cierre real, o fin proyectado (no antes de hoy)")
    desfase_dias: int | None = Field(default=None, description="Días hábiles del fin actual contra el plan inicial (+ tarde, − ventaja)")
    desfase_aprobado_dias: int = Field(default=0, description="Días ya aceptados con cambios aprobados")
    desfase_comprometido_dias: int | None = Field(
        default=None, description="Días hábiles del fin actual contra la fecha comprometida (+ tarde, − ventaja); nulo sin comprometida",
    )
    etiquetas: list[EtiquetaRead] = Field(default_factory=list)


class ProyectoRead(SubproyectoRead):
    subproyectos: list[SubproyectoRead] = Field(default_factory=list, description="Solo en un conjunto")


class ProyectoRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_proyecto: int
    nombre_proyecto: str
    lider_id: int


class ProyectoDetalle(ProyectoRead):
    padre: ProyectoRef | None = Field(default=None, description="Conjunto al que pertenece (subproyectos)")
    fecha_aceptacion_cierre: date | None = None
    aceptado_por_nombre: str | None = None
    empresas_impactadas: list[EmpresaImpactadaRead] = Field(default_factory=list)
    horas_en_tareas: Decimal = Field(description="Suma de horas asignadas en sus tareas (para el presupuesto)")


class PortafolioPage(BaseModel):
    items: list[ProyectoRead]
    total: int
    limit: int
    offset: int


class EtapaUpdate(BaseModel):
    """Las etapas se copian de la plantilla del departamento al crear el proyecto; solo se planifican horas y fechas.
    Su estatus lo sincroniza el cambio de estado del proyecto."""

    horas_estimadas: Decimal | None = Field(default=None, ge=0, max_digits=8, decimal_places=2)
    fecha_inicio_est: date | None = None
    fecha_fin_est: date | None = None


class EtapaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_etapa: int
    id_proyecto: int
    nombre_etapa: str
    orden_secuencia: int
    descripcion: str | None
    estados_permitidos: list[EstadoProyecto]
    horas_estimadas: Decimal
    horas_efectivas_reales: Decimal
    fecha_inicio_est: date | None
    fecha_fin_est: date | None
    estado_etapa: EstadoEtapa


class AsignacionCreate(BaseModel):
    id_usuario: int
    perfil_requerido: str = Field(min_length=1, max_length=100, description="Rol desempeñado en el proyecto")


class AsignacionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_asignacion: int
    id_proyecto: int
    id_usuario: int
    perfil_requerido: str
    horas_en_tareas: Decimal = Decimal(0)
    """Horas estimadas de las tareas de la persona en el proyecto (todas, incluidas las finalizadas)."""


class CostoColaborador(BaseModel):
    id_usuario: int
    nombre: str
    tipo_recurso: str
    asignado: bool = Field(description="Tiene una asignación en el proyecto (puede no tener tareas aún)")
    num_tareas: int
    horas_planeadas: Decimal
    horas_ejercidas: Decimal
    costo_hora: Decimal | None = Field(description="Solo Gerente o Administrador")
    monto_planeado: Decimal | None
    monto_ejercido: Decimal | None


class CostoEtapa(BaseModel):
    id_proyecto: int
    id_etapa: int | None = Field(description="Nula: tareas generales de un conjunto sin etapa")
    nombre: str
    horas_planeadas: Decimal
    horas_ejercidas: Decimal
    monto_planeado: Decimal | None


class CostoContrato(BaseModel):
    """Contrato de un proveedor del proyecto (monto fijo): planeado es el contrato; ejercido, lo ya pagado."""

    nombre_proveedor: str
    monto_total: Decimal | None
    monto_pagado: Decimal | None


class CostoProyecto(BaseModel):
    """Costo calculado al momento a partir de las tareas, los recursos y los contratos de proveedores (ver
    costo_service). Horas internas: planeado son todas las tareas; ejercido, las horas registradas. Contratos: planeado
    es su monto; ejercido, lo pagado. Gastos: planeado, todos; ejercido, los pagados. Los montos solo para Gerente o
    Administrador."""

    ve_montos: bool
    horas_planeadas: Decimal
    horas_ejercidas: Decimal
    monto_planeado: Decimal | None
    monto_ejercido: Decimal | None
    personas_sin_tarifa: int = Field(description="Con horas pero sin costo por hora: su monto no se suma")
    por_colaborador: list[CostoColaborador]
    por_etapa: list[CostoEtapa]
    contratos: list[CostoContrato] = Field(description="Proveedores con contrato en el proyecto (los de un conjunto, en el conjunto)")
    monto_contratos: Decimal | None
    monto_contratos_pagado: Decimal | None
    monto_gastos: Decimal | None = Field(default=None, description="Licencias, infraestructura y otros gastos")
    monto_gastos_pagado: Decimal | None = None
    monto_total_planeado: Decimal | None = Field(description="Horas internas + contratos + gastos")
    monto_total_ejercido: Decimal | None = Field(description="Horas registradas + pagos a proveedores + gastos pagados")


class CambioFechaRead(BaseModel):
    """Una entrada del historial de fechas del proyecto (en un conjunto, también de sus subproyectos)."""

    model_config = ConfigDict(from_attributes=True)

    id_cambio_fecha: int
    id_proyecto: int
    nombre_proyecto: str
    campo: str = Field(description="`fecha_tentativa` o `fecha_comprometida`")
    fecha_anterior: date | None = Field(description="Nula en la fecha inicial")
    fecha_nueva: date | None
    motivo: str | None
    actor_nombre: str
    fecha: datetime
    id_solicitud_cambio: int | None = Field(description="El cambio aprobado que la movió, si fue así")
