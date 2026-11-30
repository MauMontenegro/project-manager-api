# Encargado de la solicitud — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Aprobar una solicitud ya no crea el proyecto: se asigna un encargado, se le avisa y él (o un evaluador) arma el proyecto después.

**Architecture:** Estado nuevo `Aprobada` y columna `id_encargado` en `solicitud_demanda`; endpoint `POST /demanda/{id}/aprobar`; `crear_proyecto` exige `Aprobada` y fija al encargado como líder. En la app, el análisis elige encargado y «Armar proyecto» reutiliza `ProyectoFormModal`.

**Tech Stack:** FastAPI + SQLAlchemy 2 async + Alembic + PostgreSQL 16 (API); React + TypeScript + TanStack Query + react-hook-form (app).

**Spec:** `docs/superpowers/specs/2026-11-30-encargado-solicitud-design.md`

Repos: API en `project-manager-api`, app en `project-manager-app`; rama `feature/encargado-solicitud` en ambos.

## Global Constraints

- Estado guardado `Aprobada`; en pantalla para evaluadores y encargado: **«Por armar»**; para el solicitante, fase **«Aprobada»**.
- Aviso nuevo `TipoAvisoSolicitud.ASIGNADA = "Asignada"`. Texto en campana: «Te asignaron el proyecto «{titulo}»».
- Migración `0051`, `down_revision = "0050"`.
- Evaluadores = `actor.gestiona_equipo` (Gerente, Director, Administrador). Pueden aprobar, cambiar encargado, rechazar y armar.
- Quien arma: el encargado o un evaluador. El líder del proyecto (coordinador si es conjunto) es **siempre** `solicitud.id_encargado`.
- Encargado válido: usuario activo con `tipo_recurso` distinto de `Activo` (igual que los líderes en `ProyectoFormModal`).
- Copia en español, sin emojis; estilo según `DESIGN.md` (un acento, densidad real).
- Todo cambio relevante registra bitácora con `auditoria_service.registrar(...)` como el código vecino.

## Review Focus

1. Encargado con rol Usuario abre `/solicitudes?id=N` desde la campana → debe ver la solicitud (hoy `obtener` le daría 404). Test en Task 2.
2. Dos clics en «Aprobar» o aprobar una ya `En Ejecución` → 400 claro, sin avisos duplicados. Test en Task 2.
3. Cambiar de encargado → el aviso del anterior queda leído y el nuevo recibe el suyo; aprobar dos veces al mismo no rompe la restricción única `uq_aviso_solicitud_usuario`. Test en Task 2.
4. Un evaluador arma el proyecto mandando otro `lider_id` → 400 «El líder es el encargado de la solicitud». Test en Task 3.
5. Borrar el proyecto armado → la solicitud vuelve a `Aprobada` con el mismo encargado y se puede volver a armar. Test en Task 3.

---

### Task 1: Datos — estado, aviso, encargado y arnés de pruebas con base

**Files:**
- Create: `alembic/versions/0051_solicitud_encargado.py`
- Modify: `app/models/enums.py:64-83`, `app/models/demanda.py:28-70`, `app/schemas/control.py:505-560`
- Create: `tests/db.py` (fixture `db`), `tests/test_encargado_solicitud.py`

**Interfaces:**
- Produces: `EstadoDemanda.APROBADA`, `TipoAvisoSolicitud.ASIGNADA`, `SolicitudDemanda.id_encargado: Mapped[int | None]`, `SolicitudRead.id_encargado: int | None`, `AprobarSolicitudIn(id_encargado: int)`.
- Produces (pruebas): fixture `db` que entrega un `AsyncSession` contra `TEST_DATABASE_URL` (por omisión `postgresql+asyncpg://petroil:petroil@localhost:5435/petroil`) dentro de una transacción externa que se revierte al final (`join_transaction_mode="create_savepoint"`, así los `commit()` de los servicios no persisten). Si la base no responde, `pytest.skip`. Helpers `nuevo_usuario(db, rol, departamento) -> Usuario`, `nueva_solicitud(db, solicitante, estado, departamentos) -> SolicitudDemanda`, `actor_de(usuario) -> Actor`. Las pruebas son síncronas y llaman `asyncio.run(...)` como `tests/test_get_actor.py`.

- [ ] **Step 1: Prueba que falla** — `test_guarda_aprobada_con_encargado_y_aviso_asignada`: crea solicitud con `estado_demanda="Aprobada"`, `id_encargado=<usuario>`, y un `AvisoSolicitud(tipo="Asignada")`; `flush()` sin error y relectura con esos valores.
- [ ] **Step 2: Correr** `.venv/bin/pytest tests/test_encargado_solicitud.py -v` → FAIL (CHECK constraint / atributo inexistente).
- [ ] **Step 3: Implementar.** Enums con comentario como los vecinos. Columna `id_encargado` `BigInteger`, FK `usuario.id_usuario` `ondelete="SET NULL"`, índice. Migración 0051: `add_column` + FK + índice; reemplaza CHECK `estado_demanda` (patrón de 0048, agregando `'Aprobada'`) y el CHECK `tipo` de `aviso_solicitud` (agregando `'Asignada'`; leer el nombre real del constraint en 0044); `downgrade` inverso (las `Aprobada` pasan a `En Análisis`, borra avisos `Asignada`). Esquemas: `id_encargado` en `SolicitudRead`; `AprobarSolicitudIn`. En `SolicitudUpdate.sin_en_ejecucion` rechazar también `APROBADA` (««Aprobada» se asigna con Aprobar»).
- [ ] **Step 4: Migrar y correr.** `DATABASE_URL=postgresql+asyncpg://petroil:petroil@localhost:5435/petroil .venv/bin/alembic upgrade head` → `0051`; luego la prueba → PASS; `.venv/bin/pytest -q` → todo pasa. Probar `alembic downgrade -1 && alembic upgrade head`.
- [ ] **Step 5: Commit** `feat: estado Aprobada, aviso Asignada y encargado en la solicitud`.

### Task 2: Aprobar con encargado, visibilidad y rechazo

**Files:**
- Modify: `app/services/demanda_service.py`, `app/api/v1/endpoints/portafolio.py:97-112`
- Test: `tests/test_encargado_solicitud.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `demanda_service.aprobar(db, actor, id_solicitud: int, data: AprobarSolicitudIn) -> SolicitudRead`; `demanda_service.puede_armar(actor: Actor, s: SolicitudDemanda) -> bool` (encargado o `gestiona_equipo`); `demanda_service.cerrar_aviso_encargado(db, id_solicitud) -> None` (marca leídos los `Asignada` sin leer; no hace commit). Ruta `POST /demanda/{id_solicitud}/aprobar` → `SolicitudRead`.

- [ ] **Step 1: Pruebas que fallan:**
  - `test_aprobar_no_crea_proyecto`: evaluador aprueba una `En Análisis` con departamentos → `estado_demanda == "Aprobada"`, `id_encargado` = el elegido, ningún `Proyecto` con ese `id_solicitud`; avisos: `Evaluar` leídos, solicitante con `Aprobada`, encargado con `Asignada` sin leer.
  - `test_aprobar_exige_departamentos` → `BusinessRuleError`.
  - `test_aprobar_solo_evaluadores`: actor Usuario → `ForbiddenError`.
  - `test_encargado_inactivo_o_activo_fisico_rechazado` → `BusinessRuleError`.
  - `test_cambiar_encargado`: aprobar de nuevo una `Aprobada` con otra persona → `id_encargado` nuevo, aviso `Asignada` del anterior leído, el nuevo sin leer, el solicitante no recibe otro aviso; aprobar otra vez con la misma persona no falla.
  - `test_aprobar_resuelta_falla`: `En Ejecución`, `Rechazado`, `Retirada`, `Borrador` → `BusinessRuleError`.
  - `test_encargado_ve_la_solicitud`: Usuario encargado → `obtener` la devuelve y `listar` la incluye; otro Usuario → `NotFoundError`.
  - `test_rechazar_por_armar_cierra_aviso_encargado`: `actualizar(... estado_demanda=Rechazado, notas)` desde `Aprobada` → `Asignada` leído.
  - `test_dias_espera_solo_en_evaluacion`: `Aprobada` → `dias_espera is None`.
- [ ] **Step 2: Correr** → FAIL.
- [ ] **Step 3: Implementar.** `aprobar`: `exigir(actor.gestiona_equipo, …)`; estados válidos `Solicitado`, `En Análisis` (aprobar) o `Aprobada` (reasignar); valida encargado; en aprobación: `faltantes_analisis`, `cerrar_avisos`, `avisar_solicitante(APROBADA)`; en ambos: aviso al encargado reutilizando el patrón de `avisar_solicitante` (si existe lo re-marca sin leer), y si cambia la persona, marca leído el del anterior; bitácora «Aprobó la solicitud «…»; encargado: X» / «Cambió el encargado de «…» a X». `obtener`/`listar`: incluir `id_encargado == actor.id_usuario`. Rechazo desde `Aprobada`: llamar `cerrar_aviso_encargado`. `_leer`: `dias_espera` solo si estado en (`Solicitado`, `En Análisis`). `admite_adjuntos`: sin cambio. Actualizar docstring del módulo (flujo nuevo). Ruta en `portafolio.py` junto a `revisar`.
- [ ] **Step 4: Correr** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat: aprobar una solicitud asigna encargado sin crear el proyecto`.

### Task 3: Armar el proyecto desde una solicitud aprobada

**Files:**
- Modify: `app/services/proyecto_service.py:181-250` (`crear_proyecto`), `:365-376` (`_borrar`), `app/services/ia_service.py:185-188`
- Test: `tests/test_encargado_solicitud.py`

**Interfaces:**
- Consumes: `demanda_service.puede_armar`, `demanda_service.cerrar_aviso_encargado` (Task 2).

- [ ] **Step 1: Pruebas que fallan** (usa una plantilla existente del departamento; `ProyectoCreate` mínimo válido):
  - `test_encargado_usuario_arma_el_proyecto`: Usuario encargado crea → proyecto con `lider_id == id_encargado`, solicitud `En Ejecución`, aviso `Asignada` leído.
  - `test_gerente_arma_con_lider_encargado`: Gerente no encargado crea con `lider_id` del encargado → OK.
  - `test_lider_distinto_al_encargado_falla` → `BusinessRuleError("El líder es el encargado de la solicitud")`.
  - `test_otro_usuario_no_arma` → `ForbiddenError`.
  - `test_armar_exige_aprobada`: solicitud `En Análisis` → `BusinessRuleError` («Apruébala primero…»).
  - `test_conjunto_armado_por_encargado`: dos departamentos, `es_conjunto`, coordinador = encargado, líderes por subproyecto → 3 proyectos.
  - `test_borrar_proyecto_regresa_a_por_armar`: `_borrar` → solicitud `Aprobada`, mismo `id_encargado`.
- [ ] **Step 2: Correr** → FAIL.
- [ ] **Step 3: Implementar.** En `crear_proyecto` cargar la solicitud antes de validar permisos; reemplazar `exigir(actor.gestiona_equipo…)` por `exigir(demanda_service.puede_armar(actor, solicitud), "Solo su encargado, los Gerentes, el Director o el Administrador arman el proyecto")`; exigir estado `Aprobada` (mantener mensajes de rechazada/retirada/borrador); `lider_id == solicitud.id_encargado`; al final `cerrar_aviso_encargado`; bitácora «Armó el proyecto «…» de la solicitud «…»». `_borrar`: `EN_EJECUCION` → `APROBADA`, actualizar docstring. `ia_service.definir_proyecto`: mismo `puede_armar` (obtener primero la solicitud).
- [ ] **Step 4: Correr** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat: el encargado o un evaluador arma el proyecto de una solicitud aprobada`.

### Task 4: App — aprobar con encargado y avisos

**Files:**
- Modify: `../project-manager-app/src/types/api.ts:1116,1418-1445`, `src/api/control.ts` (hook), `src/features/solicitudes/SolicitudModal.tsx`, `src/components/layout/NotificacionesBell.tsx:69-80`

**Interfaces:**
- Consumes: `POST /demanda/{id}/aprobar` `{id_encargado}` → `Solicitud`.
- Produces: `useAprobarSolicitud()` (mutation `{id_solicitud, id_encargado}`, invalida `demanda`, `portafolio`, `notificaciones`); `Solicitud.id_encargado: number | null`; `'Aprobada'` en `ESTADOS_DEMANDA` (entre `'En Análisis'` y `'En Ejecución'`); `tipo_aviso` admite `'Asignada'`; `SolicitudModal` prop `onArmar?: (s: Solicitud) => void` (reemplaza `onAprobar`).

- [ ] **Step 1: Tipos y hook.** `tonoEstado.Aprobada='brand'`, `etiquetaEstado.Aprobada='Por armar'`; `faseDe('Aprobada')='Aprobada'`; `explicaFase.Aprobada` = «Se aprobó. Su encargado está armando el proyecto.»; para `En Ejecución` (fase también «Aprobada») mostrar «Ver el proyecto» como hoy. `RESUELTAS` no incluye `Aprobada`.
- [ ] **Step 2: Modal de análisis.** En «Decisión», `SelectField` **Encargado del proyecto** (requerido para aprobar; opciones con `useUsuarios({activo:true})` sin `tipo_recurso==='Activo'`, como `lideres` en `ProyectoFormModal`; hint «Recibe el aviso y arma el proyecto: plantilla, fechas y líderes por departamento.»). `faltan` agrega «encargado». Botón «Guardar y aprobar…» → **«Aprobar»**: guarda el análisis y llama `aprobar`; toast «Solicitud aprobada. Avisamos a {nombre}.». En `Aprobada`: el selector muestra al actual y el botón dice **«Cambiar encargado»**; además «Rechazar…» sigue visible. Texto de «Lista para aprobarse»: «Al aprobarla, su encargado recibe un aviso para armar el proyecto.». Checkbox de departamentos: «Al armarla nace un proyecto conjunto…».
- [ ] **Step 3: Campana.** Icono `UserCheck` para `Asignada`; texto «Te asignaron el proyecto «{texto}»» y subtítulo «Ármalo desde la solicitud»; `Aprobada`: «Tu solicitud «…» fue aprobada».
- [ ] **Step 4: Verificar** `pnpm typecheck` (en `project-manager-app`) → sin errores.
- [ ] **Step 5: Commit** (app) `feat: aprobar una solicitud con encargado`.

### Task 5: App — «Armar proyecto»

**Files:**
- Modify: `src/pages/Solicitudes.tsx`, `src/pages/Portafolio.tsx:70-80`, `src/features/proyectos/ProyectoFormModal.tsx:67-72,139,188,247,309-316`, `src/features/solicitudes/SolicitudModal.tsx`

**Interfaces:**
- Consumes: Task 4 (`onArmar`, `id_encargado`, `'Aprobada'`).

- [ ] **Step 1: ProyectoFormModal con solicitud.** Con `solicitud`: `lider_id` precargado con `solicitud.id_encargado` y deshabilitado (hint «Es el encargado que asignó Dirección en la solicitud.»); en conjunto, el coordinador igual; título «Armar proyecto» / «Armar proyecto conjunto»; botón de guardar «Crear proyecto».
- [ ] **Step 2: Solicitudes.** `puedeArmar(s) = s.estado_demanda === 'Aprobada' && (gestionaEquipo || s.id_encargado === sesion?.id_usuario)`. Fila: botón **«Armar proyecto»** (primario `size="sm"`) si `puedeArmar`; los evaluadores siguen con «Revisar» en `Aprobada` para cambiar encargado. `PENDIENTES` agrega `'Aprobada'`. Columna estado: debajo del badge, «Encargado: {nombre}» en `Aprobada`. Abrir una solicitud siendo encargado no evaluador: `SolicitudModal` en solo lectura con botón «Armar proyecto» en el pie (`onArmar`). `abrir(s)` respeta eso. Descripción de la página y pasos para el solicitante: paso 3 «Si se aprueba, su encargado arma el proyecto; si no, verás el motivo.». Estado vacío para encargado: igual que hoy. Al guardar el alta → navega a `/proyectos/{id}` como hoy.
- [ ] **Step 3: Portafolio.** Quitar el paso que abre `ProyectoFormModal` al aprobar; usar `onArmar` como en Solicitudes.
- [ ] **Step 4: Verificar.** `pnpm typecheck` y `pnpm build` sin errores. Con el stack local (`./arrancar.sh` o los servicios ya arriba) recorrer en el navegador: como Admin aprobar con encargado Usuario → campana del encargado (con «Ver como») muestra «Te asignaron…» → abrir → «Armar proyecto» con líder fijo → proyecto creado; probar conjunto (Desarrollo + Procesos) y «Cambiar encargado».
- [ ] **Step 5: Commit** (app) `feat: el encargado arma el proyecto desde la solicitud`.

### Task 6: Cierre

- [ ] Actualizar `API.md` (ruta `/demanda/{id}/aprobar`, regla de `POST /proyectos`) y la memoria `solicitudes-proyecto.md` (estado `Aprobada`/«Por armar», encargado, aviso `Asignada`, Gerentes siguen armando).
- [ ] Reconstruir la API local (`POSTGRES_USER=petroil POSTGRES_PASSWORD=petroil POSTGRES_DB=petroil docker compose up -d --build`) y confirmar `alembic current` = `0051` en el contenedor.
- [ ] Commit (api) `docs: aprobar con encargado`.
