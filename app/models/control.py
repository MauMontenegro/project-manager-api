"""Control de proyecto (PMO): horas registradas, gastos, líneas base, cambios, riesgos, estatus, beneficios y lecciones."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import (
    CategoriaGasto, CategoriaRiesgo, EstadoCambio, EstadoRiesgo, EstrategiaRiesgo, PartidaPresupuesto, Semaforo, TipoCambio,
    TipoLeccion, in_check,
)

if TYPE_CHECKING:
    from app.models.operacion import Tarea
    from app.models.organizacion import Usuario
    from app.models.proyecto import Proyecto

CASCADE = {"ondelete": "CASCADE", "onupdate": "CASCADE"}
RESTRICT = {"ondelete": "RESTRICT", "onupdate": "CASCADE"}
SET_NULL = {"ondelete": "SET NULL", "onupdate": "CASCADE"}


class RegistroHoras(Base):
    """Horas trabajadas por una persona en una tarea en un día. La suma es `tarea.horas_reales`."""

    __tablename__ = "registro_horas"
    __table_args__ = (
        CheckConstraint("horas > 0 AND horas <= 24", name="horas_validas"),
        UniqueConstraint("id_tarea", "id_usuario", "fecha", name="uq_registro_horas_tarea_usuario_fecha"),
    )

    id_registro: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_tarea: Mapped[int] = mapped_column(BigInteger, ForeignKey("tarea.id_tarea", **CASCADE), index=True)
    id_usuario: Mapped[int] = mapped_column(BigInteger, ForeignKey("usuario.id_usuario", **RESTRICT), index=True)
    fecha: Mapped[date] = mapped_column(Date, index=True)
    horas: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    nota: Mapped[str | None] = mapped_column(Text)
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    tarea: Mapped[Tarea] = relationship()
    usuario: Mapped[Usuario] = relationship()


class GastoProyecto(Base):
    """Costo directo que no es mano de obra ni contrato de proveedor: licencias, infraestructura, servicios."""

    __tablename__ = "gasto_proyecto"
    __table_args__ = (
        in_check("categoria", CategoriaGasto, "categoria"),
        CheckConstraint("monto > 0", name="monto_positivo"),
    )

    id_gasto: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    concepto: Mapped[str] = mapped_column(String(200))
    categoria: Mapped[str] = mapped_column(String(30))
    monto: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    fecha: Mapped[date] = mapped_column(Date)
    # Comprometido (planeado) hasta que se paga.
    pagado: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    nota: Mapped[str | None] = mapped_column(Text)

    proyecto: Mapped[Proyecto] = relationship(back_populates="gastos")


class LineaBaseProyecto(Base):
    """Foto aprobada del plan (fechas, horas, presupuesto, etapas y tareas). La versión 1 es el plan original."""

    __tablename__ = "linea_base_proyecto"
    __table_args__ = (UniqueConstraint("id_proyecto", "version", name="uq_linea_base_proyecto_version"),)

    id_linea_base: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    version: Mapped[int] = mapped_column(Integer)
    fecha: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    motivo: Mapped[str] = mapped_column(Text)
    id_usuario: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuario.id_usuario", **SET_NULL))
    registrado_por_nombre: Mapped[str] = mapped_column(String(150))
    id_cambio: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("solicitud_cambio.id_cambio", **SET_NULL))
    fecha_inicio: Mapped[date | None] = mapped_column(Date)
    fecha_comprometida: Mapped[date | None] = mapped_column(Date)
    horas_planeadas: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    presupuesto_total: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    # {"etapas": [...], "tareas": [...]} con sus fechas y horas.
    detalle: Mapped[dict[str, Any]] = mapped_column(JSONB)

    proyecto: Mapped[Proyecto] = relationship(back_populates="lineas_base")


class SolicitudCambio(Base):
    """Cambio al plan aprobado: lo propone quien gestiona y lo decide el Product Owner. Aprobado, ajusta la fecha
    comprometida y el presupuesto, y fija una nueva línea base."""

    __tablename__ = "solicitud_cambio"
    __table_args__ = (
        in_check("tipo", TipoCambio, "tipo"),
        in_check("estado", EstadoCambio, "estado"),
        in_check("partida", PartidaPresupuesto, "partida"),
    )

    id_cambio: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    titulo: Mapped[str] = mapped_column(String(200))
    descripcion: Mapped[str] = mapped_column(Text)
    justificacion: Mapped[str | None] = mapped_column(Text)
    tipo: Mapped[str] = mapped_column(String(20))
    impacto_dias: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    impacto_horas: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal(0), server_default="0")
    impacto_monto: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=Decimal(0), server_default="0")
    partida: Mapped[str] = mapped_column(String(20), default=PartidaPresupuesto.MANO_OBRA.value, server_default="Mano de obra")
    estado: Mapped[str] = mapped_column(String(20), default=EstadoCambio.PROPUESTA.value, server_default="Propuesta", index=True)
    id_solicitante: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuario.id_usuario", **SET_NULL))
    solicitante_nombre: Mapped[str] = mapped_column(String(150))
    fecha_solicitud: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revisado_por_nombre: Mapped[str | None] = mapped_column(String(150))
    fecha_revision: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    comentario_revision: Mapped[str | None] = mapped_column(Text)

    proyecto: Mapped[Proyecto] = relationship(back_populates="cambios")


class Riesgo(Base):
    """Evento incierto que afectaría al proyecto. Severidad = probabilidad × impacto (1–25). Al materializarse se
    convierte en un bloqueo."""

    __tablename__ = "riesgo"
    __table_args__ = (
        in_check("categoria", CategoriaRiesgo, "categoria"),
        in_check("estrategia", EstrategiaRiesgo, "estrategia"),
        in_check("estado", EstadoRiesgo, "estado"),
        CheckConstraint("probabilidad BETWEEN 1 AND 5", name="probabilidad_valida"),
        CheckConstraint("impacto BETWEEN 1 AND 5", name="impacto_valido"),
    )

    id_riesgo: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    titulo: Mapped[str] = mapped_column(String(200))
    descripcion: Mapped[str | None] = mapped_column(Text)
    categoria: Mapped[str] = mapped_column(String(30))
    probabilidad: Mapped[int] = mapped_column(Integer)
    impacto: Mapped[int] = mapped_column(Integer)
    estrategia: Mapped[str] = mapped_column(String(20), default=EstrategiaRiesgo.MITIGAR.value)
    plan_respuesta: Mapped[str | None] = mapped_column(Text)
    id_responsable: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuario.id_usuario", **SET_NULL))
    fecha_revision: Mapped[date | None] = mapped_column(Date)
    estado: Mapped[str] = mapped_column(String(20), default=EstadoRiesgo.ABIERTO.value, server_default="Abierto", index=True)
    id_bloqueo: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("bloqueo_interrupcion.id_bloqueo", **SET_NULL))
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    fecha_cierre: Mapped[date | None] = mapped_column(Date)

    proyecto: Mapped[Proyecto] = relationship(back_populates="riesgos")


class ReporteEstatus(Base):
    """Reporte semanal del líder: su lectura del proyecto más una foto de los indicadores calculados."""

    __tablename__ = "reporte_estatus"
    __table_args__ = (
        UniqueConstraint("id_proyecto", "semana", name="uq_reporte_estatus_semana"),
        in_check("semaforo_lider", Semaforo, "semaforo_lider"),
    )

    id_reporte: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    semana: Mapped[date] = mapped_column(Date)  # lunes
    id_usuario: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuario.id_usuario", **SET_NULL))
    autor_nombre: Mapped[str] = mapped_column(String(150))
    fecha: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    semaforo_lider: Mapped[str] = mapped_column(String(20))
    logros: Mapped[str] = mapped_column(Text)
    proximos_pasos: Mapped[str] = mapped_column(Text)
    decisiones_requeridas: Mapped[str | None] = mapped_column(Text)
    riesgos_problemas: Mapped[str | None] = mapped_column(Text)
    # Foto automática al guardar.
    porcentaje_avance: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    semaforo: Mapped[str] = mapped_column(String(20))
    semaforo_costo: Mapped[str | None] = mapped_column(String(20))
    fecha_proyectada: Mapped[date | None] = mapped_column(Date)

    proyecto: Mapped[Proyecto] = relationship(back_populates="reportes_estatus")


class BeneficioRealizado(Base):
    """Beneficio medido después de la puesta en marcha, por mes, contra lo estimado en el business case."""

    __tablename__ = "beneficio_realizado"

    id_beneficio: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    periodo: Mapped[date] = mapped_column(Date)  # primer día del mes
    monto: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    descripcion: Mapped[str | None] = mapped_column(Text)
    registrado_por_nombre: Mapped[str] = mapped_column(String(150))
    fecha_registro: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    proyecto: Mapped[Proyecto] = relationship(back_populates="beneficios")


class LeccionAprendida(Base):
    __tablename__ = "leccion_aprendida"
    __table_args__ = (
        in_check("tipo", TipoLeccion, "tipo"),
        in_check("categoria", CategoriaRiesgo, "categoria"),
    )

    id_leccion: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    tipo: Mapped[str] = mapped_column(String(20))
    categoria: Mapped[str] = mapped_column(String(30))
    descripcion: Mapped[str] = mapped_column(Text)
    recomendacion: Mapped[str | None] = mapped_column(Text)
    autor_nombre: Mapped[str] = mapped_column(String(150))
    fecha: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    proyecto: Mapped[Proyecto] = relationship(back_populates="lecciones")


class CambioFechaProyecto(Base):
    """Historial de la fecha tentativa y la comprometida del proyecto: de cuál a cuál, quién, cuándo y por qué. Las
    fechas iniciales se guardan al crearlo (sin anterior); un cambio aprobado guarda su solicitud."""

    __tablename__ = "cambio_fecha_proyecto"
    __table_args__ = (
        CheckConstraint("campo IN ('fecha_tentativa', 'fecha_comprometida')", name="campo"),
    )

    id_cambio_fecha: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(BigInteger, ForeignKey("proyecto.id_proyecto", **CASCADE), index=True)
    campo: Mapped[str] = mapped_column(String(30))
    fecha_anterior: Mapped[date | None] = mapped_column(Date)
    fecha_nueva: Mapped[date | None] = mapped_column(Date)
    motivo: Mapped[str | None] = mapped_column(Text)
    id_actor: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("usuario.id_usuario", **SET_NULL))
    actor_nombre: Mapped[str] = mapped_column(String(150))
    fecha: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    id_solicitud_cambio: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("solicitud_cambio.id_cambio", **SET_NULL))
