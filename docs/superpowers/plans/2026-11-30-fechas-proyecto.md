# Fechas del proyecto — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Las fechas del proyecto dejan de limitar tareas; se ven dos desfases (plan inicial y comprometida) y un historial de cambios de fechas con motivo.

**Architecture:** Se quitan las comparaciones contra `proyecto.fecha_fin` en `tarea_service`; tabla nueva `cambio_fecha_proyecto` alimentada desde crear/editar proyecto y desde cambios aprobados; `desfase_service` agrega `desfase_comprometido_dias`. En la app: sin `max` en fechas de tareas, motivo en el formulario del proyecto, dos desfases y tarjeta de historial en Control.

**Tech Stack:** FastAPI + SQLAlchemy 2 async + Alembic + PostgreSQL 16; React + TS + TanStack Query + react-hook-form.

**Spec:** `docs/superpowers/specs/2026-11-30-fechas-proyecto-design.md`

Repos: `project-manager-api` y `project-manager-app`, rama `feature/fechas-proyecto` (sale de `feature/encargado-solicitud`). Pruebas de API con base: `tests/db.py` (`con_db`, `nuevo_usuario`, `nueva_solicitud`, `actor_de`).

## Global Constraints

- Migración `0052`, `down_revision = "0051"`.
- `campo` ∈ {`fecha_tentativa`, `fecha_comprometida`}.
- Mensaje exacto sin motivo: «Indica el motivo del cambio de la fecha comprometida» (`BusinessRuleError`, 422).
- Se conserva: fin del proyecto ≥ `fecha_registro`; presupuesto de horas limita tareas.
- La tentativa sigue alimentando presupuesto automático, reportes y `fecha_fin` (no cambiar `Proyecto.fecha_fin`).
- Etiquetas en pantalla: «vs. plan inicial» y «vs. comprometida».

## Review Focus

1. Mover en la tabla una tarea más allá de la comprometida → se guarda (antes `422`). Test en Task 1.
2. Editar solo el nombre del proyecto → no crea filas de historial ni pide motivo. Test en Task 2.
3. Fijar la comprometida por primera vez (antes nula) sin motivo → se acepta y queda en historial. Test en Task 2.
4. Cambio aprobado con `impacto_dias` en un conjunto → una fila por subproyecto movido, con `id_solicitud_cambio`. Test en Task 2.
5. Proyecto sin comprometida → `desfase_comprometido_dias` nulo (no 0). Test en Task 3.

---

### Task 1: Las fechas del proyecto no limitan tareas

**Files:** Modify `app/services/tarea_service.py:262-300`; Create `tests/test_fechas_proyecto.py`.

- [ ] **Step 1: Pruebas que fallan** (proyecto armado con el helper `proyecto_con_fechas(db, tentativa, comprometida) -> Proyecto` que se agrega a `tests/db.py`: crea gerente, solicitud aprobada y llama `proyecto_service.crear_proyecto`):
  - `test_tarea_puede_pasar_del_fin_del_proyecto`: `await tarea_service._validar_limites(db, p, inicio=comprometida+5d, fin=comprometida+10d, horas=0)` no lanza.
  - `test_acortar_fechas_con_tareas_despues`: inserta una `Tarea` con fin > nueva comprometida; `validar_proyecto_contra_tareas` no lanza.
  - `test_fin_antes_del_registro_sigue_fallando`: `fecha_comprometida = fecha_registro - 1d` → `BusinessRuleError`.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_fechas_proyecto.py -q` → 2 FAIL (las dos primeras), 1 PASS.
- [ ] **Step 3:** Quitar el bucle de fechas de `_validar_limites` (dejar horas) y la lista `fuera` de `validar_proyecto_contra_tareas`; actualizar docstrings («las fechas del proyecto no limitan tareas»).
- [ ] **Step 4:** `.venv/bin/pytest -q` → todo pasa.
- [ ] **Step 5:** Commit `feat: las fechas del proyecto ya no limitan las tareas`.

### Task 2: Historial de fechas con motivo

**Files:** Create `alembic/versions/0052_cambio_fecha_proyecto.py`; Modify `app/models/control.py` (modelo `CambioFechaProyecto`), `app/models/__init__.py`, `app/schemas/proyecto.py` (`ProyectoUpdate.motivo_fechas`, `CambioFechaRead`), `app/services/proyecto_service.py` (crear/actualizar), `app/services/control_service.py:_aplicar`, `app/api/v1/endpoints/control.py`; Create `app/services/historial_fechas_service.py`.

**Interfaces:**
- Produces: `historial_fechas_service.registrar(db, actor: Actor | None, proyecto: Proyecto, campo: str, anterior: date | None, nueva: date | None, motivo: str | None, id_solicitud_cambio: int | None = None) -> None` (no commit; no hace nada si anterior == nueva).
- Produces: `historial_fechas_service.listar(db, actor, id_proyecto) -> list[CambioFechaRead]` (en un conjunto incluye subproyectos; más reciente primero). `CambioFechaRead`: `id_cambio_fecha, id_proyecto, nombre_proyecto, campo, fecha_anterior, fecha_nueva, motivo, actor_nombre, fecha, id_solicitud_cambio`.
- Route: `GET /proyectos/{id_proyecto}/historial-fechas` → `list[CambioFechaRead]` (visibilidad como `GET /proyectos/{id}`).

- [ ] **Step 1: Pruebas que fallan:**
  - `test_crear_registra_fechas_iniciales`: proyecto con tentativa y comprometida → 2 filas, `fecha_anterior` nula.
  - `test_editar_solo_nombre_no_registra`.
  - `test_mover_comprometida_exige_motivo` → `BusinessRuleError` con el mensaje exacto; con `motivo_fechas="Retraso del proveedor"` → fila con ese motivo, anterior y nueva correctas.
  - `test_primera_comprometida_sin_motivo_se_acepta`.
  - `test_tentativa_sin_motivo_se_acepta`.
  - `test_cambio_aprobado_registra_con_su_solicitud`: aprobar una `SolicitudCambio` con `impacto_dias=3` (vía `control_service.decidir_cambio`) → fila `fecha_comprometida` con `id_solicitud_cambio` y motivo = descripción.
  - `test_historial_de_conjunto_incluye_subproyectos`.
- [ ] **Step 2:** correr → FAIL.
- [ ] **Step 3:** Implementar. Migración 0052 (tabla del diseño, FKs `proyecto` CASCADE, `usuario` SET NULL, `solicitud_cambio` SET NULL, índice por `id_proyecto`, CHECK de `campo`). En `crear_proyecto` (y `crear_subproyecto`) registrar fechas iniciales de cada proyecto creado tras `flush`. En `actualizar_proyecto`: sacar `motivo_fechas` de `cambios` antes del `setattr`; por cada campo de fecha que cambia: exigir motivo si es `fecha_comprometida` y `anterior` no es nula; registrar. En `_aplicar`: registrar por cada `p` movido (comprometida y, si cambió, tentativa). Endpoint en `control.py`.
- [ ] **Step 4:** `DATABASE_URL=postgresql+asyncpg://petroil:petroil@localhost:5435/petroil .venv/bin/alembic upgrade head` (y `downgrade -1 && upgrade head`); `.venv/bin/pytest -q` → todo pasa.
- [ ] **Step 5:** Commit `feat: historial de fechas del proyecto con motivo`.

### Task 3: Desfase contra la fecha comprometida

**Files:** Modify `app/services/desfase_service.py`, `app/schemas/proyecto.py:190-197`.

- [ ] **Step 1: Pruebas que fallan:** `test_desfase_comprometido`: proyecto con comprometida = hoy y una tarea con fin hoy + 5 días hábiles → tras `desfase_service.aplicar(db, [p])`, `p.desfase_comprometido_dias == 5`; `test_sin_comprometida_es_nulo`.
- [ ] **Step 2:** correr → FAIL.
- [ ] **Step 3:** En `aplicar`, `p.desfase_comprometido_dias = dias_habiles_entre(config, p.fecha_comprometida, fin)` si ambos, si no `None` (el conjunto usa su comprometida consolidada). Campo en el esquema de lectura junto a `desfase_dias` con descripción «Días hábiles del fin actual contra la fecha comprometida (+ tarde, − ventaja); nulo sin comprometida».
- [ ] **Step 4:** `.venv/bin/pytest -q` → pasa.
- [ ] **Step 5:** Commit `feat: desfase contra la fecha comprometida`.

### Task 4: App

**Files:** `src/types/api.ts`, `src/api/control.ts` (`useHistorialFechas(idProyecto)`), `src/features/tareas/TareaFormModal.tsx:120-130,226-228`, `src/features/tareas/TablaTareas.tsx:578-583`, `src/features/proyectos/ProyectoFormModal.tsx`, `src/features/proyectos/fechasProyecto.tsx`, `src/features/control/ControlTab.tsx`.

- [ ] **Step 1:** Tipos: `desfase_comprometido_dias: number | null` en `ProyectoBase`; `CambioFecha`; `motivo_fechas?: string | null` en el update. Hook `useHistorialFechas` (`['historial-fechas', id]`), invalidado por `useUpdateProyecto` y por la decisión de cambios.
- [ ] **Step 2:** Tareas: quitar `max={pFin}` y la validación «No puede pasar del fin del proyecto»; si `pFin` ya no se usa, quitarlo.
- [ ] **Step 3:** `ProyectoFormModal` (solo edición, no conjunto): si cambia tentativa o comprometida, `TextArea` **Motivo del cambio de fechas** (requerido si cambia una comprometida que tenía valor; hint «Queda en el historial de fechas del proyecto.»); se envía como `motivo_fechas`. Quitar el texto «Se calculan con el calendario laboral al definir el fin; mientras, sin límite.» solo si habla de límite de tareas (revisar línea ~398).
- [ ] **Step 4:** Control: en `PronosticoCard` el bloque «Desfase» pasa a dos: «Desfase vs. plan inicial» (`p.desfase_dias`) y «Desfase vs. comprometida» (el actual de pronóstico). `fechasProyecto.detalle` agrega «· vs. comprometida ±N días» si no es nulo. Tarjeta nueva `HistorialFechasCard` en `ControlTab` debajo de Líneas base: tabla Fecha · Campo · Anterior → Nueva · Motivo · Quién (+ Subproyecto en conjunto); vacío «Aún no cambian las fechas del proyecto.».
- [ ] **Step 5:** `pnpm -s typecheck` y `pnpm -s build` sin errores; commit (app) `feat: fechas del proyecto sin límite, dos desfases e historial`.

### Task 5: Cierre

- [ ] `API.md` (límites de tareas, `motivo_fechas`, `GET /historial-fechas`, `desfase_comprometido_dias`) y memoria `fechas-proyecto.md`.
- [ ] Reconstruir la API local y confirmar `alembic current` = `0052`.
- [ ] Commit (api) `docs: fechas del proyecto e historial`.
