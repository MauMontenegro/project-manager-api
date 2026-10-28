from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.models.enums import EstadoHito, EstadoPago
from app.schemas.tarea import TareaRelacionada

Monto = Field(ge=0, max_digits=14, decimal_places=2)


def _fechas_coherentes(inicio: date | None, fin: date | None) -> None:
    if inicio and fin and fin < inicio:
        raise ValueError("La fecha de fin no puede ser anterior a la de inicio")


# ---------- Catálogo ----------
class ProveedorIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=150)
    contacto_nombre: str | None = Field(default=None, max_length=150)
    contacto_correo: EmailStr | None = Field(default=None, max_length=150)
    contacto_telefono: str | None = Field(default=None, max_length=50)
    notas: str | None = Field(default=None, max_length=2000)


class ProveedorUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=150)
    contacto_nombre: str | None = Field(default=None, max_length=150)
    contacto_correo: EmailStr | None = Field(default=None, max_length=150)
    contacto_telefono: str | None = Field(default=None, max_length=50)
    notas: str | None = Field(default=None, max_length=2000)
    activo: bool | None = Field(default=None, description="Inactivo: ya no se ofrece para contratos ni recursos nuevos")


class ProveedorRead(BaseModel):
    id_proveedor: int
    nombre: str
    contacto_nombre: str | None
    contacto_correo: str | None
    contacto_telefono: str | None
    notas: str | None
    activo: bool
    fecha_creacion: datetime
    contratos: int = Field(description="Proyectos en que tiene contrato (solo los visibles para quien consulta)")
    contratos_abiertos: int = Field(description="De proyectos que no han cerrado")
    recursos_externos: int = Field(description="Personas activas del Equipo que pertenecen al proveedor")
    monto_contratado: Decimal | None = Field(description="Suma de sus contratos visibles; solo Gerente o Administrador")
    monto_pagado: Decimal | None


# ---------- Contratos ----------
class ContratoIn(BaseModel):
    id_proveedor: int
    numero_contrato: str | None = Field(default=None, max_length=50)
    alcance: str | None = Field(default=None, max_length=4000)
    monto_total: Decimal = Monto
    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    id_responsable: int | None = Field(default=None, description="Persona de la DTI que administra el contrato")

    @model_validator(mode="after")
    def validar(self) -> "ContratoIn":
        _fechas_coherentes(self.fecha_inicio, self.fecha_fin)
        return self


class ContratoUpdate(BaseModel):
    """El proveedor de un contrato no cambia: se elimina y se registra otro."""

    numero_contrato: str | None = Field(default=None, max_length=50)
    alcance: str | None = Field(default=None, max_length=4000)
    monto_total: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    id_responsable: int | None = None


class PagoIn(BaseModel):
    concepto: str = Field(min_length=1, max_length=200)
    monto: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    id_hito: int | None = Field(default=None, description="Entregable cuya aprobación libera el pago (del proyecto o de su familia)")
    fecha_programada: date | None = None


class PagoUpdate(BaseModel):
    """`fecha_pago` registra el pago (solo si está liberado); `null` lo deshace."""

    concepto: str | None = Field(default=None, min_length=1, max_length=200)
    monto: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    id_hito: int | None = None
    fecha_programada: date | None = None
    fecha_pago: date | None = None
    referencia: str | None = Field(default=None, max_length=100, description="Factura, folio o referencia de la transferencia")


class PagoRead(BaseModel):
    id_pago: int
    concepto: str
    monto: Decimal | None = Field(description="Solo Gerente o Administrador")
    id_hito: int | None
    nombre_hito: str | None
    estado_hito: EstadoHito | None
    fecha_programada: date | None
    fecha_pago: date | None
    referencia: str | None
    estado: EstadoPago


class AvanceProveedor(BaseModel):
    """Lo que hace el proveedor en el proyecto (todas las partes de la familia)."""

    tareas: int
    finalizadas: int
    vencidas: int = Field(description="Sin finalizar con la fecha límite vencida")
    porcentaje: Decimal = Field(description="Tareas finalizadas sobre el total")
    entregables_pendientes: int = Field(description="Hitos y entregables de sus tareas o de sus pagos aún sin aprobar")
    entregables_atrasados: int
    esperando: list[TareaRelacionada] = Field(
        description="Tareas de la DTI sin terminar que esperan alguna tarea del proveedor sin terminar"
    )


class ContratoRead(BaseModel):
    id_contrato: int
    id_proyecto: int
    id_proveedor: int
    nombre_proveedor: str
    proveedor_activo: bool
    contacto_nombre: str | None
    contacto_correo: str | None
    contacto_telefono: str | None
    numero_contrato: str | None
    alcance: str | None
    fecha_inicio: date | None
    fecha_fin: date | None
    id_responsable: int | None
    nombre_responsable: str | None
    fecha_creacion: datetime
    # Montos: solo Gerente o Administrador.
    monto_total: Decimal | None
    monto_programado: Decimal | None = Field(description="Suma de sus pagos")
    monto_liberado: Decimal | None = Field(description="Pagos liberados aún sin pagar: se pueden pagar ya")
    monto_pagado: Decimal | None
    monto_sin_programar: Decimal | None = Field(description="Parte del contrato que aún no se divide en pagos")
    pagos: list[PagoRead]
    avance: AvanceProveedor


class ContratoProyectoRead(ContratoRead):
    """Contrato visto desde la lista de un proveedor: con el proyecto al que pertenece."""

    nombre_proyecto: str
    estado_proyecto: str
