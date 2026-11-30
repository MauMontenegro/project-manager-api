from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.departamento import Etiqueta, proyecto_etiqueta
from app.models.enums import DepartamentoProyecto, EstadoProyecto, Semaforo, in_check

if TYPE_CHECKING:
    from app.models.demanda import SolicitudDemanda
    from app.models.control import (
        BeneficioRealizado, GastoProyecto, LeccionAprendida, LineaBaseProyecto, ReporteEstatus, Riesgo, SolicitudCambio,
    )
    from app.models.operacion import BloqueoInterrupcion, EtapaProyecto, HitoEntregable, Tarea
    from app.models.organizacion import Usuario
    from app.models.tablas_uniones import AsignacionRecurso, ProyectoEmpresaImpactada

CASCADE_CHILD = {"cascade": "all, delete-orphan", "passive_deletes": True}


class Proyecto(Base):
    __tablename__ = "proyecto"
    __table_args__ = (
        in_check("estado_proyecto", EstadoProyecto, "estado_proyecto"),
        in_check("departamento", DepartamentoProyecto, "departamento"),
        # Un conjunto no pertenece a un departamento ni tiene padre; un subproyecto siempre tiene departamento.
        CheckConstraint(
            "NOT es_conjunto OR (departamento IS NULL AND id_proyecto_padre IS NULL)",
            name="conjunto_valido",
        ),
        CheckConstraint("id_proyecto_padre IS NULL OR departamento IS NOT NULL", name="subproyecto_con_departamento"),
        CheckConstraint("porcentaje_avance BETWEEN 0 AND 100", name="porcentaje_avance_valido"),
        CheckConstraint("horas_presupuestadas IS NULL OR horas_presupuestadas >= 0", name="horas_presupuestadas_no_negativas"),
        in_check("semaforo", Semaforo, "semaforo"),
        CheckConstraint(
            "product_owner_id IS NULL OR (product_owner_nombre IS NULL AND product_owner_correo IS NULL"
            " AND product_owner_id_area IS NULL)",
            name="product_owner_unico",
        ),
    )

    id_proyecto: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_solicitud: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("solicitud_demanda.id_solicitud", ondelete="SET NULL", onupdate="CASCADE"),
        unique=True,
    )
    lider_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    # Espacio al que pertenece. Nulo en los conjuntos y en proyectos antiguos aún sin asignar.
    departamento: Mapped[str | None] = mapped_column(String(50), index=True)
    # Proyecto conjunto: agrupa un subproyecto por departamento y consolida su avance, fechas y semáforo
    # (conjunto_service). Tiene etapas propias (plantilla «General») que su líder mueve a mano, y tareas generales.
    es_conjunto: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    id_proyecto_padre: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("proyecto.id_proyecto", ondelete="RESTRICT", onupdate="CASCADE"), index=True
    )
    # Equipo de trabajo (workspace) al que pertenece; opcional. Un subproyecto toma siempre el de su conjunto.
    id_equipo_trabajo: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("equipo_trabajo.id_equipo_trabajo", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )
    # Product Owner: valida que los resultados sean correctos (funge como cliente). Una persona del sistema o, si no
    # tiene cuenta, una externa: nombre, correo y área de la empresa a la que representa.
    product_owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE"), index=True
    )
    product_owner_nombre: Mapped[str | None] = mapped_column(String(150))
    product_owner_correo: Mapped[str | None] = mapped_column(String(150))
    product_owner_id_area: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("area.id_area", ondelete="SET NULL", onupdate="CASCADE")
    )
    nombre_proyecto: Mapped[str] = mapped_column(String(200))
    problema_oportunidad: Mapped[str] = mapped_column(Text)
    objetivo: Mapped[str] = mapped_column(Text)
    alcance: Mapped[str] = mapped_column(Text)
    fuera_de_alcance: Mapped[str] = mapped_column(Text)
    # Nombre de una de sus etapas (las define la plantilla del departamento, o la «General» en un conjunto).
    etapa_actual: Mapped[str | None] = mapped_column(String(100), index=True)
    estado_proyecto: Mapped[str] = mapped_column(String(50), default=EstadoProyecto.SIN_ATENDER.value, index=True)
    porcentaje_avance: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0.00"), server_default="0.00")
    # Día en que se creó; con el fin es la base del presupuesto automático de horas.
    fecha_registro: Mapped[date] = mapped_column(Date, default=date.today, server_default=func.current_date())
    # Inicio real: se fija al iniciar el proyecto (o si arranca solo al moverse una tarea).
    fecha_inicio: Mapped[date | None] = mapped_column(Date)
    fecha_tentativa: Mapped[date | None] = mapped_column(Date)
    fecha_comprometida: Mapped[date | None] = mapped_column(Date)
    fecha_real_cierre: Mapped[date | None] = mapped_column(Date)
    # Calculado por semaforo_service a partir del avance y las fechas; no se edita a mano.
    # Presupuesto de horas: la suma de las horas de las tareas no puede excederlo (nulo = sin límite).
    # Se calcula con el calendario laboral entre inicio y fin, salvo que se haya fijado a mano.
    horas_presupuestadas: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    horas_presupuestadas_manual: Mapped[bool] = mapped_column(default=False, server_default="false")
    semaforo: Mapped[str] = mapped_column(String(20), default=Semaforo.VERDE.value, index=True)
    semaforo_motivo: Mapped[str | None] = mapped_column(String(200))
    semaforo_fecha: Mapped[date | None] = mapped_column(Date)
    # Semáforo de costo (valor ganado: CPI y costo estimado al terminar vs. presupuesto); nulo si aún no hay con qué medir.
    semaforo_costo: Mapped[str | None] = mapped_column(String(20), index=True)
    semaforo_costo_motivo: Mapped[str | None] = mapped_column(String(200))
    # Plantilla de fases con la que se creó (nula en los conjuntos y en los creados antes de las plantillas).
    id_plantilla_proyecto: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("plantilla_proyecto.id_plantilla_proyecto", ondelete="SET NULL", onupdate="CASCADE")
    )
    # Fin proyectado por la ruta crítica de sus tareas (ver pronostico_service).
    fecha_proyectada: Mapped[date | None] = mapped_column(Date)
    # Presupuesto en dinero (lo ven y editan Gerente y Administrador). Nulo = sin definir.
    presupuesto_mano_obra: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    presupuesto_proveedores: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    presupuesto_otros: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    # Cierre formal: aceptación del Product Owner (o de quien gestiona en su nombre).
    fecha_aceptacion_cierre: Mapped[date | None] = mapped_column(Date)
    aceptado_por_nombre: Mapped[str | None] = mapped_column(String(150))
    comentario_cierre: Mapped[str | None] = mapped_column(Text)

    # No mapeado: suma de horas de sus tareas, la llena proyecto_service.obtener_proyecto.
    horas_en_tareas = Decimal("0.00")

    @property
    def presupuesto_total(self) -> Decimal | None:
        partes = [self.presupuesto_mano_obra, self.presupuesto_proveedores, self.presupuesto_otros]
        return None if all(p is None for p in partes) else sum((p for p in partes if p is not None), Decimal("0.00"))

    @property
    def fecha_fin(self) -> date | None:
        """Fin del proyecto para delimitar tareas: la comprometida o, si no hay, la tentativa."""
        return self.fecha_comprometida or self.fecha_tentativa

    solicitud: Mapped[SolicitudDemanda | None] = relationship(back_populates="proyecto")
    lider: Mapped[Usuario] = relationship(back_populates="proyectos_liderados", foreign_keys=[lider_id])
    padre: Mapped[Proyecto | None] = relationship(back_populates="subproyectos", remote_side="Proyecto.id_proyecto")
    # Se borran explícitamente antes que el conjunto (proyecto_service.eliminar_proyecto); el FK es RESTRICT.
    subproyectos: Mapped[list[Proyecto]] = relationship(
        back_populates="padre", order_by="Proyecto.departamento", passive_deletes="all"
    )
    etiquetas: Mapped[list[Etiqueta]] = relationship(
        secondary=proyecto_etiqueta, order_by=Etiqueta.nombre, passive_deletes=True
    )
    business_case: Mapped[BusinessCase | None] = relationship(back_populates="proyecto", uselist=False, **CASCADE_CHILD)
    etapas: Mapped[list[EtapaProyecto]] = relationship(
        back_populates="proyecto", order_by="EtapaProyecto.orden_secuencia", **CASCADE_CHILD
    )
    hitos: Mapped[list[HitoEntregable]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    tareas: Mapped[list[Tarea]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    bloqueos: Mapped[list[BloqueoInterrupcion]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    gastos: Mapped[list[GastoProyecto]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    lineas_base: Mapped[list[LineaBaseProyecto]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    cambios: Mapped[list[SolicitudCambio]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    riesgos: Mapped[list[Riesgo]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    reportes_estatus: Mapped[list[ReporteEstatus]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    beneficios: Mapped[list[BeneficioRealizado]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    lecciones: Mapped[list[LeccionAprendida]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    asignaciones: Mapped[list[AsignacionRecurso]] = relationship(back_populates="proyecto", **CASCADE_CHILD)
    empresas_impactadas: Mapped[list[ProyectoEmpresaImpactada]] = relationship(
        back_populates="proyecto", **CASCADE_CHILD
    )
    notas: Mapped[list[NotaProyecto]] = relationship(back_populates="proyecto", **CASCADE_CHILD)


class BusinessCase(Base):
    """Justificación económica: beneficios anuales esperados. La evaluación financiera (ROI, payback, B/C) se calcula
    al momento contra la inversión (ver valor_service)."""

    __tablename__ = "business_case"
    __table_args__ = (CheckConstraint("horizonte_meses > 0", name="horizonte_positivo"),)

    id_business_case: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), unique=True
    )
    ahorro_anual: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=Decimal("0.00"), server_default="0.00")
    costo_evitado_anual: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=Decimal("0.00"), server_default="0.00")
    ingreso_anual: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=Decimal("0.00"), server_default="0.00")
    costo_operacion_anual: Mapped[Decimal] = mapped_column(Numeric(15, 2), default=Decimal("0.00"), server_default="0.00")
    capacidad_liberada_horas: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), server_default="0.00")
    # Nula: la inversión es el presupuesto total del proyecto (o su costo planeado).
    inversion: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    horizonte_meses: Mapped[int] = mapped_column(Integer, default=36, server_default="36")
    beneficios_cualitativos: Mapped[str | None] = mapped_column(Text)
    supuestos: Mapped[str | None] = mapped_column(Text)

    proyecto: Mapped[Proyecto] = relationship(back_populates="business_case")


class NotaProyecto(Base):
    """Nota libre de la PMO sobre el proyecto (acuerdos, contexto, pendientes). Sus cambios quedan en la bitácora."""

    __tablename__ = "nota_proyecto"

    id_nota: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    id_proyecto: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("proyecto.id_proyecto", ondelete="CASCADE", onupdate="CASCADE"), index=True
    )
    id_autor: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("usuario.id_usuario", ondelete="SET NULL", onupdate="CASCADE")
    )
    autor_nombre: Mapped[str] = mapped_column(String(150))
    texto: Mapped[str] = mapped_column(Text)
    # Las fijadas se muestran primero.
    fijada: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    fecha_edicion: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    proyecto: Mapped[Proyecto] = relationship(back_populates="notas")
