"""Control PMO: horas, presupuesto en dinero, valor ganado, líneas base, cambios, riesgos, estatus, valor y cierre

- `registro_horas`: horas por persona, tarea y día (`tarea.horas_reales` es su suma). Migra las horas reales existentes.
- `proyecto`: presupuesto en dinero por partida, semáforo de costo, fecha proyectada y aceptación de cierre.
- Nuevas: `gasto_proyecto`, `solicitud_cambio`, `linea_base_proyecto`, `riesgo`, `reporte_estatus`,
  `beneficio_realizado`, `leccion_aprendida`.
- `business_case` se rehace (estaba vacía) con beneficios anuales; la evaluación financiera se calcula.
- `solicitud_demanda`: título, departamento, horas, fecha deseada, beneficio y criterios de priorización.
- Se quitan tablas sin uso: `proyecto_dependencia`, `registro_retrabajo`, `compromiso_cliente`,
  `evaluacion_financiera`, `actualizacion_avance`, `realizacion_valor`.
- Se quita el estatus manual «Bloqueado» de proyectos y etapas (pasan a «Activo»).

Revision ID: 0031
Revises: 0030
Create Date: 2026-10-27
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0031"
down_revision: Union[str, None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CASCADE = {"ondelete": "CASCADE", "onupdate": "CASCADE"}
RESTRICT = {"ondelete": "RESTRICT", "onupdate": "CASCADE"}
SET_NULL = {"ondelete": "SET NULL", "onupdate": "CASCADE"}
ESTADOS = "'Sin Iniciar', 'Activo', 'En Revisión', 'Pausado', 'Cancelado', 'Completado'"


def _en(columna: str, valores: list[str]) -> str:
    return f"{columna} IN ({', '.join(repr(v) for v in valores)})"


def _id(nombre: str) -> sa.Column:
    return sa.Column(nombre, sa.BigInteger(), sa.Identity(always=False), primary_key=True)


def _proyecto() -> sa.Column:
    return sa.Column("id_proyecto", sa.BigInteger(), sa.ForeignKey("proyecto.id_proyecto", **CASCADE), nullable=False, index=True)


def _ahora(nombre: str) -> sa.Column:
    return sa.Column(nombre, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    # ---------- sin «Bloqueado» ----------
    op.execute("UPDATE proyecto SET estado_proyecto = 'Activo' WHERE estado_proyecto = 'Bloqueado'")
    op.execute("UPDATE etapa_proyecto SET estado_etapa = 'Activo' WHERE estado_etapa = 'Bloqueado'")
    op.execute("UPDATE etapa_proyecto SET estados_permitidos = array_remove(estados_permitidos, 'Bloqueado')")
    op.execute("UPDATE plantilla_etapa SET estados_permitidos = array_remove(estados_permitidos, 'Bloqueado')")
    op.drop_constraint("estado_proyecto", "proyecto", type_="check")
    op.create_check_constraint("estado_proyecto", "proyecto", f"estado_proyecto IN ({ESTADOS})")
    op.drop_constraint("estado_etapa", "etapa_proyecto", type_="check")
    op.create_check_constraint("estado_etapa", "etapa_proyecto", f"estado_etapa IN ({ESTADOS})")

    # ---------- proyecto ----------
    for nombre, tipo in [
        ("semaforo_costo", sa.String(20)), ("semaforo_costo_motivo", sa.String(200)), ("fecha_proyectada", sa.Date()),
        ("presupuesto_mano_obra", sa.Numeric(15, 2)), ("presupuesto_proveedores", sa.Numeric(15, 2)),
        ("presupuesto_otros", sa.Numeric(15, 2)), ("fecha_aceptacion_cierre", sa.Date()),
        ("aceptado_por_nombre", sa.String(150)), ("comentario_cierre", sa.Text()),
    ]:
        op.add_column("proyecto", sa.Column(nombre, tipo, nullable=True))
    op.create_index("ix_proyecto_semaforo_costo", "proyecto", ["semaforo_costo"])

    # ---------- registro de horas ----------
    op.create_table(
        "registro_horas",
        _id("id_registro"),
        sa.Column("id_tarea", sa.BigInteger(), sa.ForeignKey("tarea.id_tarea", **CASCADE), nullable=False, index=True),
        sa.Column("id_usuario", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", **RESTRICT), nullable=False, index=True),
        sa.Column("fecha", sa.Date(), nullable=False, index=True),
        sa.Column("horas", sa.Numeric(5, 2), nullable=False),
        sa.Column("nota", sa.Text()),
        _ahora("fecha_creacion"),
        sa.CheckConstraint("horas > 0 AND horas <= 24", name="horas_validas"),
        sa.UniqueConstraint("id_tarea", "id_usuario", "fecha", name="uq_registro_horas_tarea_usuario_fecha"),
    )
    # Las horas reales ya capturadas quedan como un registro del día en que se finalizó la tarea (24 h por día como
    # máximo: el excedente se reparte en los días anteriores).
    op.execute("""
        INSERT INTO registro_horas (id_tarea, id_usuario, fecha, horas, nota)
        SELECT t.id_tarea, t.id_usuario,
               COALESCE((t.fecha_finalizacion AT TIME ZONE 'America/Mexico_City')::date, t.fecha_fin) - d.n,
               LEAST(t.horas_reales - 24 * d.n, 24), 'Horas reales registradas al finalizar'
        FROM tarea t
        CROSS JOIN LATERAL generate_series(0, CEIL(t.horas_reales / 24.0)::int - 1) AS d(n)
        WHERE t.horas_reales IS NOT NULL AND t.horas_reales > 0 AND t.id_proveedor IS NULL
    """)

    # ---------- gastos ----------
    op.create_table(
        "gasto_proyecto",
        _id("id_gasto"), _proyecto(),
        sa.Column("concepto", sa.String(200), nullable=False),
        sa.Column("categoria", sa.String(30), nullable=False),
        sa.Column("monto", sa.Numeric(15, 2), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("pagado", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("nota", sa.Text()),
        sa.CheckConstraint(_en("categoria", ["Licencias", "Infraestructura", "Servicios", "Otro"]), name="categoria"),
        sa.CheckConstraint("monto > 0", name="monto_positivo"),
    )

    # ---------- control de cambios y líneas base ----------
    op.create_table(
        "solicitud_cambio",
        _id("id_cambio"), _proyecto(),
        sa.Column("titulo", sa.String(200), nullable=False),
        sa.Column("descripcion", sa.Text(), nullable=False),
        sa.Column("justificacion", sa.Text()),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("impacto_dias", sa.Integer(), server_default="0", nullable=False),
        sa.Column("impacto_horas", sa.Numeric(10, 2), server_default="0", nullable=False),
        sa.Column("impacto_monto", sa.Numeric(15, 2), server_default="0", nullable=False),
        sa.Column("partida", sa.String(20), server_default="Mano de obra", nullable=False),
        sa.Column("estado", sa.String(20), server_default="Propuesta", nullable=False, index=True),
        sa.Column("id_solicitante", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", **SET_NULL)),
        sa.Column("solicitante_nombre", sa.String(150), nullable=False),
        _ahora("fecha_solicitud"),
        sa.Column("revisado_por_nombre", sa.String(150)),
        sa.Column("fecha_revision", sa.DateTime(timezone=True)),
        sa.Column("comentario_revision", sa.Text()),
        sa.CheckConstraint(_en("tipo", ["Alcance", "Plazo", "Costo", "Recursos"]), name="tipo"),
        sa.CheckConstraint(_en("estado", ["Propuesta", "Aprobada", "Rechazada"]), name="estado"),
        sa.CheckConstraint(_en("partida", ["Mano de obra", "Proveedores", "Otros"]), name="partida"),
    )
    op.create_table(
        "linea_base_proyecto",
        _id("id_linea_base"), _proyecto(),
        sa.Column("version", sa.Integer(), nullable=False),
        _ahora("fecha"),
        sa.Column("motivo", sa.Text(), nullable=False),
        sa.Column("id_usuario", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", **SET_NULL)),
        sa.Column("registrado_por_nombre", sa.String(150), nullable=False),
        sa.Column("id_cambio", sa.BigInteger(), sa.ForeignKey("solicitud_cambio.id_cambio", **SET_NULL)),
        sa.Column("fecha_inicio", sa.Date()),
        sa.Column("fecha_comprometida", sa.Date()),
        sa.Column("horas_planeadas", sa.Numeric(12, 2), nullable=False),
        sa.Column("presupuesto_total", sa.Numeric(15, 2)),
        sa.Column("detalle", JSONB(), nullable=False),
        sa.UniqueConstraint("id_proyecto", "version", name="uq_linea_base_proyecto_version"),
    )

    # ---------- riesgos ----------
    op.create_table(
        "riesgo",
        _id("id_riesgo"), _proyecto(),
        sa.Column("titulo", sa.String(200), nullable=False),
        sa.Column("descripcion", sa.Text()),
        sa.Column("categoria", sa.String(30), nullable=False),
        sa.Column("probabilidad", sa.Integer(), nullable=False),
        sa.Column("impacto", sa.Integer(), nullable=False),
        sa.Column("estrategia", sa.String(20), nullable=False),
        sa.Column("plan_respuesta", sa.Text()),
        sa.Column("id_responsable", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", **SET_NULL)),
        sa.Column("fecha_revision", sa.Date()),
        sa.Column("estado", sa.String(20), server_default="Abierto", nullable=False, index=True),
        sa.Column("id_bloqueo", sa.BigInteger(), sa.ForeignKey("bloqueo_interrupcion.id_bloqueo", **SET_NULL)),
        _ahora("fecha_creacion"),
        sa.Column("fecha_cierre", sa.Date()),
        sa.CheckConstraint(_en("categoria", ["Alcance", "Plazo", "Costo", "Calidad", "Proveedor", "Tecnología", "Organizacional"]), name="categoria"),
        sa.CheckConstraint(_en("estrategia", ["Evitar", "Mitigar", "Transferir", "Aceptar"]), name="estrategia"),
        sa.CheckConstraint(_en("estado", ["Abierto", "Materializado", "Cerrado"]), name="estado"),
        sa.CheckConstraint("probabilidad BETWEEN 1 AND 5", name="probabilidad_valida"),
        sa.CheckConstraint("impacto BETWEEN 1 AND 5", name="impacto_valido"),
    )

    # ---------- estatus semanal ----------
    op.create_table(
        "reporte_estatus",
        _id("id_reporte"), _proyecto(),
        sa.Column("semana", sa.Date(), nullable=False),
        sa.Column("id_usuario", sa.BigInteger(), sa.ForeignKey("usuario.id_usuario", **SET_NULL)),
        sa.Column("autor_nombre", sa.String(150), nullable=False),
        _ahora("fecha"),
        sa.Column("semaforo_lider", sa.String(20), nullable=False),
        sa.Column("logros", sa.Text(), nullable=False),
        sa.Column("proximos_pasos", sa.Text(), nullable=False),
        sa.Column("decisiones_requeridas", sa.Text()),
        sa.Column("riesgos_problemas", sa.Text()),
        sa.Column("porcentaje_avance", sa.Numeric(5, 2), nullable=False),
        sa.Column("semaforo", sa.String(20), nullable=False),
        sa.Column("semaforo_costo", sa.String(20)),
        sa.Column("fecha_proyectada", sa.Date()),
        sa.UniqueConstraint("id_proyecto", "semana", name="uq_reporte_estatus_semana"),
        sa.CheckConstraint(_en("semaforo_lider", ["Verde", "Amarillo", "Rojo"]), name="semaforo_lider"),
    )

    # ---------- valor y cierre ----------
    op.drop_table("evaluacion_financiera")
    op.drop_table("business_case")
    op.create_table(
        "business_case",
        _id("id_business_case"),
        sa.Column("id_proyecto", sa.BigInteger(), sa.ForeignKey("proyecto.id_proyecto", **CASCADE), nullable=False),
        sa.Column("ahorro_anual", sa.Numeric(15, 2), server_default="0.00", nullable=False),
        sa.Column("costo_evitado_anual", sa.Numeric(15, 2), server_default="0.00", nullable=False),
        sa.Column("ingreso_anual", sa.Numeric(15, 2), server_default="0.00", nullable=False),
        sa.Column("costo_operacion_anual", sa.Numeric(15, 2), server_default="0.00", nullable=False),
        sa.Column("capacidad_liberada_horas", sa.Numeric(10, 2), server_default="0.00", nullable=False),
        sa.Column("inversion", sa.Numeric(15, 2)),
        sa.Column("horizonte_meses", sa.Integer(), server_default="36", nullable=False),
        sa.Column("beneficios_cualitativos", sa.Text()),
        sa.Column("supuestos", sa.Text()),
        sa.UniqueConstraint("id_proyecto", name="uq_business_case_id_proyecto"),
        sa.CheckConstraint("horizonte_meses > 0", name="horizonte_positivo"),
    )
    op.create_table(
        "beneficio_realizado",
        _id("id_beneficio"), _proyecto(),
        sa.Column("periodo", sa.Date(), nullable=False),
        sa.Column("monto", sa.Numeric(15, 2), nullable=False),
        sa.Column("descripcion", sa.Text()),
        sa.Column("registrado_por_nombre", sa.String(150), nullable=False),
        _ahora("fecha_registro"),
    )
    op.create_table(
        "leccion_aprendida",
        _id("id_leccion"), _proyecto(),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("categoria", sa.String(30), nullable=False),
        sa.Column("descripcion", sa.Text(), nullable=False),
        sa.Column("recomendacion", sa.Text()),
        sa.Column("autor_nombre", sa.String(150), nullable=False),
        _ahora("fecha"),
        sa.CheckConstraint(_en("tipo", ["Acierto", "Mejora"]), name="tipo"),
        sa.CheckConstraint(_en("categoria", ["Alcance", "Plazo", "Costo", "Calidad", "Proveedor", "Tecnología", "Organizacional"]), name="categoria"),
    )

    # ---------- demanda ----------
    op.add_column("solicitud_demanda", sa.Column("titulo", sa.String(200), server_default="", nullable=False))
    op.alter_column("solicitud_demanda", "titulo", server_default=None)
    for nombre, tipo in [
        ("departamento", sa.String(50)), ("horas_estimadas", sa.Numeric(10, 2)), ("fecha_deseada", sa.Date()),
        ("beneficio_anual_estimado", sa.Numeric(15, 2)), ("valor_negocio", sa.Integer()), ("urgencia", sa.Integer()),
        ("riesgo_no_hacer", sa.Integer()), ("alineacion_estrategica", sa.Integer()), ("notas_analisis", sa.Text()),
    ]:
        op.add_column("solicitud_demanda", sa.Column(nombre, tipo, nullable=True))
    op.create_index("ix_solicitud_demanda_departamento", "solicitud_demanda", ["departamento"])
    for c in ("valor_negocio", "urgencia", "riesgo_no_hacer", "alineacion_estrategica"):
        op.create_check_constraint(f"{c}_valido", "solicitud_demanda", f"{c} IS NULL OR {c} BETWEEN 1 AND 5")

    # ---------- limpieza ----------
    for tabla in ("proyecto_dependencia", "registro_retrabajo", "compromiso_cliente", "actualizacion_avance", "realizacion_valor"):
        op.drop_table(tabla)


def downgrade() -> None:
    raise NotImplementedError("0031 elimina tablas y estatus: para regresar, restaura un respaldo previo de la base")
