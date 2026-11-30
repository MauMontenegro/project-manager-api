# Fechas del proyecto: sin límite a tareas, dos desfases e historial con motivo

Pedido por el usuario el 2026-11-30.

## Intención

La fecha tentativa del proyecto es solo una base, y la comprometida es el punto desde el que se cuenta el atraso
comprometido. Ninguna debe impedir planear tareas más allá de ellas. El usuario quiere ver dos desfases (contra el
plan inicial y contra la fecha comprometida) y un historial de los cambios de esas fechas con su motivo.

## Metas

- Ninguna fecha del proyecto limita las fechas de sus tareas (crear, editar, mover en tabla/kanban/cronograma,
  editar las fechas del proyecto, cambios aprobados).
- Se conserva: el fin del proyecto no puede ser anterior a su registro; el presupuesto de horas sigue limitando.
- Dos desfases en días hábiles:
  - **Contra el plan inicial** (`desfase_dias`, ya existe; base = última tarea de la línea base v1).
  - **Contra la fecha comprometida** (nuevo, `desfase_comprometido_dias`): fin esperado (proyectado por ruta crítica
    o cierre real) − fecha comprometida. Nulo sin comprometida.
- Historial de fechas por proyecto: campo (tentativa / comprometida), fecha anterior, fecha nueva, quién, cuándo y
  motivo.
- Motivo **obligatorio** al cambiar una comprometida que ya tenía valor; opcional en la tentativa y al fijar la
  comprometida por primera vez.

## No metas

- La tentativa sigue como base del presupuesto automático de horas, reportes y proyección (decisión del usuario).
- No cambia el semáforo ni `desfase_aprobado_dias`.
- No hay aprobación del cambio de fecha (las solicitudes de cambio siguen como están).

## Enfoques

- **A) Historial derivado de la bitácora**: sin migración, pero sin motivo. Descartado por el usuario.
- **B) Tabla propia con motivo** (elegido por el usuario).

## Diseño

**Datos (migración 0052).** Tabla `cambio_fecha_proyecto`: `id_cambio_fecha`, `id_proyecto` (FK, cascade),
`campo` (`fecha_tentativa` | `fecha_comprometida`, CHECK), `fecha_anterior` (nula), `fecha_nueva` (nula),
`motivo` (texto, nulo), `id_actor` (FK usuario, SET NULL), `actor_nombre`, `fecha` (timestamp, default now),
`id_solicitud_cambio` (FK, nula: cuando lo movió un cambio aprobado).

**API.**
- `tarea_service._validar_limites` y `validar_proyecto_contra_tareas` dejan de comparar con `proyecto.fecha_fin`.
- `ProyectoUpdate.motivo_fechas: str | None`. Al actualizar, por cada fecha que cambia se registra una fila; si la
  comprometida tenía valor y cambia sin motivo → `422` «Indica el motivo del cambio de la fecha comprometida».
- Al crear el proyecto (y sus subproyectos) se registran las fechas iniciales que traiga (anterior nula, sin motivo).
- Un cambio aprobado que mueve la comprometida (`control_service`) registra la fila con `id_solicitud_cambio` y su
  descripción como motivo; también si ajusta la tentativa.
- `GET /proyectos/{id}/historial-fechas` → lista más reciente primero; en un conjunto incluye la de sus
  subproyectos (con nombre del proyecto). Misma visibilidad que el proyecto.
- `ProyectoRead.desfase_comprometido_dias: int | None` calculado en `desfase_service` junto al otro (en un conjunto,
  contra su comprometida consolidada).

**App.**
- Quitar `max={pFin}` y la validación «No puede pasar del fin del proyecto» en `TareaFormModal` y `TablaTareas`.
- `ProyectoFormModal` (edición): si cambia alguna fecha aparece **Motivo del cambio de fechas**; requerido si cambia
  una comprometida existente.
- Mostrar los dos desfases donde hoy se muestra el desfase (Control y `fechasProyecto`), con etiquetas «vs. plan
  inicial» y «vs. comprometida».
- Sección **Historial de fechas** en el proyecto (pestaña Control, junto a cambios y líneas base): tabla con fecha,
  campo, anterior → nueva, motivo, quién; en un conjunto, columna de subproyecto.

## Decisiones del builder (mías, corregibles)

- La rama sale de `feature/encargado-solicitud` porque ambas tocan `ProyectoFormModal`.
- Un conjunto no edita sus fechas (se consolidan); su historial muestra el de sus subproyectos.
- Las fechas iniciales al crear se guardan en el historial para que se vea de dónde partió.
