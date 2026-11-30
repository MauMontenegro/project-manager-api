# Referencia del Backend y la API — Petroil Project Manager

Documento de referencia para el desarrollo del frontend. Describe convenciones, enums, modelos de datos, reglas de negocio y todos los endpoints disponibles.

- **Base URL (local):** `http://localhost:8000`
- **Prefijo de la API:** `/api/v1`
- **Documentación interactiva (OpenAPI):** `/docs` (Swagger) y `/openapi.json` (útil para generar clientes tipados)
- **Health check:** `GET /health` → `{"status": "ok"}`
- **Formato:** JSON (`Content-Type: application/json`)
- **Autenticación:** `Authorization: Bearer <token>` en todo `/api/v1`: el access token del login corporativo (Auth0 de Petroil). Con `AUTH_ENABLED=false` (desarrollo) no se pide token y cada petición actúa como un Administrador local; con `LOCAL_ID_USUARIO=<id>` ese Administrador local es esa persona del Equipo (para probar perfil, tareas propias y menciones). Ver §2.5.
- **CORS:** permitido para `http://localhost:3000` y `http://localhost:5173` (configurable con `CORS_ORIGINS`).

---

## 1. Stack

| Capa | Tecnología |
| :--- | :--- |
| Lenguaje / framework | Python 3.12, FastAPI (asíncrono) |
| ORM | SQLAlchemy 2.0 (`AsyncSession`) + `asyncpg` |
| Base de datos | PostgreSQL 16 |
| Validación | Pydantic v2 |
| Migraciones | Alembic |

Arquitectura en capas: `api/v1/endpoints` (HTTP) → `services` (reglas de negocio) → `models` (SQLAlchemy). El esquema relacional tiene 17 tablas en 3FN; ver `arquitectura-base-datos-petroil.md`.

---

## 2. Convenciones de la API

### 2.1 Tipos de datos en JSON

| Tipo | Representación | Ejemplo |
| :--- | :--- | :--- |
| Identificadores | entero | `12` |
| **Decimales** (horas, porcentajes, dinero, `dias_impacto`) | **string** | `"80.00"` |
| Fechas (`date`) | `YYYY-MM-DD` | `"2026-10-06"` |
| Fecha-hora (`datetime`) | ISO 8601 en UTC | `"2026-10-06T18:12:19Z"` |
| Enums | string exacto, **con tildes y mayúsculas** | `"En Revisión"` |

> **Importante:** los decimales llegan como string. Al **enviarlos** se aceptan tanto número como string (`80` o `"80.00"`). En el frontend conviértalos con `Number()`/una librería decimal solo para mostrar o calcular.
>
> Los `datetime` que se **envían** deben incluir zona horaria (`Z` o `+00:00`); si no, el backend responde 422.

### 2.2 PATCH parcial

Los `PATCH` aceptan solo los campos a modificar. Enviar un campo no nulable con `null` produce un error 422 (ver §2.4).

### 2.3 Paginación

Solo el portafolio (`GET /proyectos`) devuelve un envoltorio con total. El resto de listados devuelven un **arreglo simple** y aceptan `limit` (1–200, default 50) y `offset` (≥ 0) cuando se indica.

```json
{ "items": [ ... ], "total": 134, "limit": 50, "offset": 0 }
```

### 2.4 Errores

| Código | Cuándo | Forma del `detail` |
| :--- | :--- | :--- |
| `404` | El recurso referenciado no existe (incluye FKs en el cuerpo) | `string` |
| `409` | Conflicto: duplicados (correo, empresa, código de área, asignación, orden de etapa, solicitud ya usada) o violación de integridad en BD | `string` |
| `422` (regla de negocio) | Cambio de ciclo inválido (etapa, estatus o avance), usuario inactivo, proyecto cerrado, bloqueo ya cerrado, fechas incoherentes, campo nulo no permitido | `string` |
| `422` (validación de esquema) | Tipo, rango o enum inválido en el cuerpo/query | `array` de objetos `{loc, msg, type}` (formato estándar de FastAPI) |

El frontend debe distinguir ambos 422 comprobando si `detail` es `string` o `array`.

```json
{ "detail": "El estatus 'Pausado' no está permitido en 'Análisis y Viabilidad'. Permitidos: Sin Iniciar, Activo, En Revisión, Cancelado" }
```

---

### 2.5 Autenticación y permisos

**Login corporativo (Auth0).** La app obtiene el access token de Auth0 (`AUTH0_DOMAIN`, `AUTH0_AUDIENCE`) y lo manda en cada petición. La API valida firma RS256 contra el JWKS del tenant, emisor, audience y vigencia (`401` si algo falla) y reconoce a la persona por su cuenta de Auth0.

- **Primer acceso:** la cuenta aún no está ligada. La API consulta `/userinfo` del tenant y busca en el Equipo por correo (el de la cuenta corporativa; la conexión `petroil-employees` no permite registrarse, así que se confía aunque `email_verified` sea falso) y, con `AUTH0_LIGAR_POR_NUMERO=true`, por número de empleado (`numero_empleado`; la conexión de empleados puede traer `100` + el número). Actívalo solo si la conexión de empleados es la única de la aplicación de Auth0 y no permite registrarse. Un `kid` desconocido recarga las llaves del tenant a lo más una vez por minuto. Se liga solo si hay exactamente una persona activa sin otra cuenta; queda en la bitácora (`accion="auth0"`). Sin coincidencia → `403` «No tienes acceso a este sistema…» con lo que tecleó la persona; persona inactiva → `403`; `/userinfo` no responde → `503`.
- **Token del asistente:** JWT HS256 de solo lectura firmado con `SECRET_KEY` (ver §asistente); solo `GET` a las rutas de consulta.
- Arranque (o si nadie puede administrar): `docker compose exec api python -m app.cli.alta_admin <correo> "Nombre"`.

Con `AUTH_ENABLED=false`, la sesión actúa como la persona `LOCAL_ID_USUARIO` **con su rol** (cambiándolo se prueba cada perfil); sin ella, como un Administrador local.

**Visibilidad (qué se puede consultar).** Además de lo que cada rol puede modificar, la lectura de proyectos se acota por rol (`app/services/visibilidad.py`):

- Administrador: todos.
- Gerente y Líder: los de su departamento (el Gerente, también los que aún no tienen departamento).
- Cualquiera: los que lidera, en los que está asignado o tiene alguna tarea.
- Un proyecto conjunto se ve entero: quien ve una parte (el conjunto o un subproyecto) ve el conjunto y todos sus subproyectos.

Aplica a `GET /proyectos` (portafolio), `/proyectos/{id}` y sus etapas, asignaciones, involucrados y tareas; `/tareas/{id}`, su actividad, involucrados, reprogramaciones y comentarios; `/bloqueos`, `/bloqueos/resumen` y `/bloqueos/{id}`; `/usuarios/{id}/asignaciones` (salvo `GET /proyectos/{id}/asignaciones/candidatos/{id_usuario}/proyectos`, para quien asigna), y `GET /tareas?id_usuario=` de otra persona (sus recurrentes y las de proyectos visibles). Lo que no se puede ver responde **`404`**, como si no existiera. Sin cambios: el directorio de personas, la capacidad y los conteos de los equipos de trabajo.

| Rol | Puede |
| :--- | :--- |
| `Administrador` | Todo: cualquier departamento, otorgar cualquier rol, configuración, catálogos, eliminar proyectos y empresas, ver costos y bitácora global. |
| `Gerente` | Gestionar personas y ausencias de **su** departamento (y darles rol `Usuario` o `Líder`), sus proyectos, etapas y etiquetas; evaluar y aprobar solicitudes de cualquier departamento (nombra al encargado) y armar sus proyectos y conjuntos; catálogos, costos y bitácora global. |
| `Líder` | Gestionar los proyectos que lidera (editar, ciclo, tareas, asignaciones). No aprueba solicitudes ni gestiona personas o configuración. No ve `costo_hora`. |
| `Usuario` | Consultar; trabajar **sus** tareas (moverlas, horas reales, comentarios), sus tareas recurrentes y ausencias; gestionar proyectos solo si lidera alguno. No ve `costo_hora` (viene `null`). |

Errores: `401` sin token, token inválido o expirado; `403` cuenta no registrada en el Equipo o acción fuera de su alcance.

---

## 3. Enumeraciones

Los valores se envían y reciben **tal cual** se muestran aquí.

| Enum | Valores |
| :--- | :--- |
| `Departamento` | `Dirección`, `Infraestructura`, `Procesos`, `Desarrollo de Software` |
| `TipoRecurso` | `Interno`, `Externo`, `Activo` |
| `RolSistema` | `Administrador`, `Gerente`, `Líder`, `Usuario` |
| `NivelSkill` | `Básico`, `Intermedio`, `Experto` |
| `TipoAusencia` | `Vacaciones`, `Permiso`, `Incapacidad`, `Capacitación`, `Otro` |
| `EstadoProyecto` | `Sin Iniciar`, `Activo`, `En Revisión`, `Pausado`, `Cancelado`, `Completado` (un bloqueo se registra como bloqueo, no como estatus) |
| `Semaforo` | `Verde`, `Amarillo`, `Rojo` |
| `NivelImpacto` | `Alto`, `Medio`, `Bajo` |
| `NombreEtapa` | `Análisis y Viabilidad`, `Diseño y Planificación`, `Construcción y Ejecución`, `Pruebas y Validación`, `Despliegue y Cierre` |
| `EstadoEtapa` | mismos valores que `EstadoProyecto` |
| `EstadoTarea` | `Pendiente`, `En progreso`, `En revisión`, `Finalizado` |
| `CausaRaiz` (bloqueos) | `Cambio de Prioridad`, `Dependencia Externa`, `Falta de Información`, `Recurso Reasignado`, `Incidente Operativo`, `Cambio de Alcance`, `Retrabajo`, `Espera del Cliente`, `Decisión Pendiente`, `Dependencia Interna` (solo la registra el sistema) |
| `ResponsableOrigen` | `DTI`, `Cliente`, `Tercero` |
| `EstadoPago` (calculado) | `Programado`, `Liberado`, `Pagado` |

Enums del modelo de datos que **aún no tienen endpoints** (para futuras pantallas): `EstadoHito` (`Pendiente`, `Entregado`, `Aprobado`, `Atrasado`), `EstadoCompromiso` (`Pendiente`, `Cumplido`, `Vencido`, `Cancelado`), `TipoDependencia` (`Bloqueante`, `Secuencial`, `Informativa`).

---

## 4. Modelo de dominio (visión para el frontend)

```
Empresa 1─M Área 1─M Usuario
                       │ (líder)
Empresa/Área/Usuario ─ SolicitudDemanda 1─1 Proyecto ◄── lider_id (Usuario)
                                            │
        ┌───────────────┬───────────────────┼───────────────────┐
   Empresas impactadas  Etapas (1─M)   Bloqueos (1─M)   [aún sin API: business case, evaluación
   (M:N, con nivel)       │                 │            financiera, hitos, retrabajo, avances,
                                         (por etapa)     compromisos, valor, dependencias]
   Asignaciones (Usuario ↔ Proyecto)
```

Orden de creación obligatorio (por FKs): **Empresa → Área → Usuario → Proyecto (crea sus 5 etapas) → Asignación / Bloqueo**.

---

## 5. Reglas de negocio

1. **Ciclo de vida del proyecto.** Todos los proyectos (de las tres áreas) recorren cinco macro-etapas. El proyecto tiene una `etapa_actual`, un estatus (`estado_proyecto`) y un `porcentaje_avance` **calculado con las tareas**. Cada etapa vale 20 % del proyecto:

   | # | Etapa | Porción del avance | Estatus permitidos | Qué pasa |
   | :-: | :--- | :--- | :--- | :--- |
   | 1 | `Análisis y Viabilidad` | 0 – 20 % | `Sin Iniciar`, `Activo`, `En Revisión`, `Cancelado` | Se define el "Qué" (levantamientos, requerimientos, viabilidad) |
   | 2 | `Diseño y Planificación` | 20 – 40 % | `Activo`, `En Revisión`, `Pausado`, `Cancelado` | Se define el "Cómo" (arquitectura, cronogramas, flujos To-Be) |
   | 3 | `Construcción y Ejecución` | 40 – 60 % | `Activo`, `Pausado`, `Cancelado` | Se construye (programar, instalar hardware, redactar manuales) |
   | 4 | `Pruebas y Validación` | 60 – 80 % | `Activo`, `En Revisión`, `Cancelado` | Se valida (QA, UAT, pruebas de estrés, simulaciones) |
   | 5 | `Despliegue y Cierre` | 80 – 100 % | `Activo`, `Completado` | Se lanza y finaliza (Go-Live, encendido, capacitación, cierre) |

   - Un proyecto nace en `Análisis y Viabilidad` · `Sin Iniciar` · 0 %, con sus cinco etapas creadas.
   - Se avanza solo a la **siguiente** etapa; se puede **regresar** a cualquier anterior (retrabajo).
   - El estatus debe estar entre los permitidos por la etapa. Al cambiar de etapa sin indicar estatus se usa `Activo`.
   - **Avance**: cada etapa aporta 20 % × tareas `Finalizado` / tareas de la etapa. Una etapa sin tareas aporta su 20 % si ya se pasó y 0 % si es la actual o posterior. Un proyecto `Completado` está al 100 %. El avance no se envía nunca.
   - **Avance automático**: al finalizar la última tarea pendiente de la etapa actual, el proyecto pasa solo a la siguiente etapa como `Activo` (en la etapa 5 queda `Completado`). Un proyecto `Sin Iniciar` pasa a `Activo` en cuanto quien lo gestiona saca una de sus tareas de `Pendiente`. Los cambios manuales de ciclo no disparan este avance (así se puede regresar a una etapa ya terminada).
   - `Completado` fija `fecha_real_cierre` (la enviada o, por defecto, hoy). `Completado` y `Cancelado` son definitivos: tampoco admiten cambios en sus tareas.
   - Las etapas anteriores a la actual quedan `Completado`; la actual toma el estatus del proyecto; las posteriores, `Sin Iniciar`.

   Etapa y estatus **no** se editan con `PATCH /proyectos/{id}`; solo con `PATCH /proyectos/{id}/estado` (o solos, por las tareas).
2. **Líder activo.** `lider_id` debe ser un usuario existente y `activo = true`.
3. **Solicitud obligatoria y única.** Todo proyecto nace de una solicitud aprobada (`Aprobada`, «Por armar»), que solo puede originar uno; su líder es el encargado de la solicitud y al crearlo pasa a `En Ejecución`.
4. **Empresas impactadas.** Una empresa puede impactarse en varias de sus áreas (una entrada por área, cada una con su nivel y notas); no se puede repetir la misma empresa + área en un proyecto. Empresas y áreas deben existir y cada área pertenecer a su empresa.
5. **Etapas.** Son siempre las cinco macro-etapas (orden 1–5); no se crean ni se borran. Solo se planifican horas y fechas.
6. **Asignaciones.** Son por proyecto completo: el usuario debe estar activo, el proyecto no puede estar `Completado` ni `Cancelado`, y un usuario no puede asignarse dos veces al mismo proyecto.
7. **Semáforo calculado.** `semaforo` no se envía (si llega, se ignora): el backend lo calcula y explica en `semaforo_motivo`.
   - *Avance esperado a hoy*: cada etapa con `fecha_inicio_est` y `fecha_fin_est` cubre su 20 % (regla 1) de forma lineal entre esas fechas.
   - `Rojo`: fecha comprometida vencida sin completar, o avance real ≥ 15 puntos por debajo del esperado.
   - `Amarillo`: entre 5 y 15 puntos por debajo, o faltan ≤ 14 días para la fecha comprometida y aún no está en `Despliegue y Cierre`.
   - `Verde`: en cualquier otro caso (incluye proyectos sin fechas para evaluar).
   - `Completado`: `Verde`, o `Rojo` si cerró después de la fecha comprometida. `Cancelado`: conserva su último semáforo.
   - Se recalcula al crear, editar, cambiar el ciclo o planificar etapas, y una vez al día al consultar el portafolio o un proyecto.
8. **Bloqueos.** Se reportan sobre una tarea (o una etapa). `dias_impacto`/`horas_impacto` son tiempo **hábil** calculado por el backend (nunca se envían); un bloqueo sin `fecha_fin_bloqueo` está **abierto** y devuelve su tiempo hasta ahora. Ver §6.6.
9. **Usuarios.** El correo es único. `DELETE` es una **baja lógica** (`activo = false`): el usuario sigue apareciendo en los listados salvo que se filtre por `activo=true`.
10. **Portafolio por empresa.** `id_empresa` coincide con proyectos donde la empresa es una de las **impactadas** o la **solicitante** de la demanda de origen.

---

## 6. Endpoints

Todas las rutas van bajo `/api/v1`.

### 6.1 Catálogos organizacionales

#### `POST /empresas` → `201`
```json
{ "nombre_empresa": "Petroil Combustibles", "division": "Combustibles", "grupo": "Petroil" }
```
Respuesta `EmpresaRead`:
```json
{ "id_empresa": 1, "nombre_empresa": "Petroil Combustibles", "division": "Combustibles",
  "grupo": "Petroil", "activo": true, "fecha_creacion": "2026-10-06T18:12:19Z" }
```
Errores: `409` nombre duplicado.

#### `GET /empresas` → `200`
Arreglo de `EmpresaRead`, ordenado por nombre. Sin paginación.

#### `DELETE /empresas/{id_empresa}` → `204`
Elimina la empresa y sus áreas. Solo Administrador (`403`). `404` si no existe; `409` si está en uso: impactada en algún proyecto, con solicitudes de demanda, o con áreas usadas por solicitudes o compromisos de cliente.

#### `POST /empresas/eliminar` → `200`
Eliminación en lote. Cuerpo `{ "ids": [int] }` (1–500). Elimina las que no están en uso (con sus áreas) y reporta las demás sin fallar:
```json
{ "eliminadas": [13, 14],
  "no_eliminadas": [{ "id_empresa": 1, "nombre_empresa": "Corporativo", "motivo": "En uso: 1 proyecto la tiene como impactada" }] }
```
Solo Administrador (`403`). Cada baja queda en la bitácora (`entidad = "empresa"`).

#### `POST /areas` → `201`
```json
{ "id_empresa": 1, "nombre_area": "DTI", "codigo_area": "DTI-01" }
```
Respuesta `AreaRead`: el mismo cuerpo más `id_area`.
Errores: `404` empresa inexistente; `409` `codigo_area` duplicado.

#### `GET /areas` → `200`
Query: `id_empresa` (opcional). Arreglo de `AreaRead`, ordenado por nombre.

#### `GET /puestos` → `200`
Catálogo administrable de puestos de la DTI. Arreglo de `PuestoRead` (`{ "id_puesto": 1, "nombre_puesto": "Administrador" }`), ordenado por nombre. La migración 0002 lo siembra con: Administrador, Gerente, Coordinador, Líder Técnico, Especialista, Analista, Desarrollador, Técnico.

#### `POST /puestos` → `201`
```json
{ "nombre_puesto": "Arquitecto de Soluciones" }
```
1–100 caracteres (se recortan espacios). Errores: `409` nombre duplicado (sin distinguir mayúsculas).

#### `DELETE /puestos/{id_puesto}` → `204`
Elimina el puesto. Errores: `404` inexistente; `409` si alguna persona (activa o no) lo tiene asignado.

---

### 6.2 Equipo: recursos

Un recurso es una persona **interna**, un **externo** (proveedor/consultor) o un **activo** no humano (servidor, licencia, ambiente).

**`UsuarioRead`**
```json
{ "id_usuario": 2, "tipo_recurso": "Interno", "nombre": "Beto Dev", "correo": "beto@petroil.com",
  "id_puesto": 7, "departamento": "Desarrollo de Software", "id_jefe": 4, "rol": "Usuario",
  "skills": [{ "nombre": "Python", "nivel": "Experto" }, { "nombre": "React", "nivel": "Intermedio" }],
  "capacidad_horas_semanales": "40.00", "porcentaje_proyectos": "80.00", "costo_hora": "450.00",
  "id_proveedor": null, "nombre_proveedor": null, "fecha_fin_contrato": null, "activo": true }
```
`costo_hora` llega `null` a los Usuarioes. `id_puesto`/`departamento` pueden ser `null` en registros anteriores a la migración 0002.

#### `POST /usuarios` → `201`
| Campo | Tipo | Obligatorio | Reglas |
| :--- | :--- | :---: | :--- |
| `tipo_recurso` | `TipoRecurso` | no | default `Interno` |
| `nombre` | string | sí | 1–150 caracteres |
| `correo` | email | personas | único (sin distinguir mayúsculas); no aplica a activos |
| `id_puesto` | int | personas | debe existir en `/puestos` |
| `departamento` | `Departamento` | sí | Gerente: solo el suyo |
| `id_jefe` | int | no | persona existente, no activo; sin ciclos («reporta a») |
| `rol` | `RolSistema` | no | default `Usuario`; un Gerente puede dar `Líder`; `Gerente` y `Administrador` solo los otorga el Administrador |
| `skills` | `{nombre, nivel}[]` | no | máx. 30; nombres nuevos se agregan al catálogo; repetidos se ignoran |
| `capacidad_horas_semanales` | decimal | sí | 0–999 |
| `porcentaje_proyectos` | decimal | no | 0–100, default 100 (el resto es operación/soporte) |
| `costo_hora` | decimal | no | ≥ 0 |
| `id_proveedor`, `fecha_fin_contrato` | int, date | externos | `id_proveedor` (del catálogo `/proveedores`) obligatorio en externos; se limpian en otros tipos. La respuesta trae además `nombre_proveedor` |
| `activo` | bool | no | default `true` |

Errores: `403` fuera de alcance; `404` puesto/jefe inexistente; `409` correo duplicado; `422` reglas por tipo o ciclo de jefatura.

#### `GET /usuarios` → `200`
Query: `id_puesto`, `departamento`, `tipo_recurso`, `id_jefe`, `skill` (sin distinguir mayúsculas) + `nivel_min`, `activo`, `q`, `limit`, `offset`.

#### `GET /usuarios/{id}` · `PATCH /usuarios/{id}` · `DELETE /usuarios/{id}`
PATCH acepta cualquier subconjunto; `null` solo en campos opcionales; `skills` reemplaza la lista. DELETE es baja lógica (no puedes darte de baja a ti mismo).

#### `GET /usuarios/{id}/asignaciones` → `200`
Asignaciones con su proyecto resuelto, `horas_en_tareas` (sus tareas en el proyecto), `vigente` (proyecto activo) y `costo_estimado` (`horas_en_tareas × costo_hora`, solo para quien ve costos).

#### `GET|POST /usuarios/{id}/ausencias` · `DELETE /ausencias/{id}`
`{tipo, fecha_inicio, fecha_fin, nota?}`. Las gestiona la propia persona o quien gestiona su departamento. `409` si se traslapa con otra.

#### `GET /usuarios/{id}/bitacora` → `200`
Historial de cambios que afectan a la persona (altas, ediciones con `cambios: {campo: [antes, después]}`, ausencias, asignaciones).

### 6.2.1 Catálogos, capacidad y sesión

| Endpoint | Descripción |
| :--- | :--- |
| `GET /sesion` | Usuario autenticado: `{id_usuario, nombre, correo, rol, departamento, auth_habilitada}`. |
| `GET /perfil` | `UsuarioRead` de quien inició sesión. `404` si la sesión no está ligada a una persona del Equipo. |
| `PATCH /perfil` | Cada persona edita lo suyo: `{ nombre?, skills? }` (skills reemplaza la lista). Puesto, rol, capacidad, etc. los cambia su gerente con `PATCH /usuarios/{id}`. Queda en la bitácora. |
| `GET /skills` | Catálogo `{id_skill, nombre, personas}`. |
| `PATCH /skills/{id}` | Renombrar (`{nombre}`); `409` si ya existe → fusionar. Administrador/Gerente. |
| `POST /skills/{id}/fusionar` | `{id_destino}`: mueve a las personas (conservando el nivel más alto) y elimina el origen. |
| `DELETE /skills/{id}` | Lo quita del catálogo y de todas las personas. |
| `GET /capacidad` | Ver abajo. |
| `GET /bitacora` | Últimos cambios (`entidad`, `limit`). Administrador/Gerente. |

**`GET /capacidad`** — Query: `desde` (se ajusta al lunes; default hoy), `semanas` (1–26, default 12), `id_usuario` o filtros `departamento`, `id_puesto`, `tipo_recurso`, `skill`, `nivel_min`. Devuelve por persona activa `{id_usuario, capacidad_planificable, semanas: [{inicio, horas_disponibles, horas_asignadas, utilizacion, dias_ausencia}]}`. `horas_asignadas` de cada semana son las horas de tareas que caen en ella.

Modelo: planificable = capacidad × `porcentaje_proyectos`; disponibles de la semana = planificable × días hábiles sin ausencia / 5; la carga sale solo de las tareas no finalizadas: sus horas se reparten entre los días hábiles de sus fechas. Las asignaciones no consumen capacidad. No cuentan tareas de etapas `Completado`/`Cancelado` ni proyectos `Completado`, `Cancelado` o `Pausado`. `utilizacion` es `null` si no hay horas disponibles.

---

### 6.3 Proyectos y portafolio

**`ProyectoRead`** (usado en el listado)
```json
{ "id_proyecto": 1, "nombre_proyecto": "Portal", "problema_oportunidad": "...", "objetivo": "...",
  "alcance": "...", "fuera_de_alcance": "...", "fecha_tentativa": null, "fecha_comprometida": "2026-12-15",
  "fecha_registro": "2026-09-20", "fecha_inicio": "2026-10-01", "fecha_real_cierre": null, "horas_presupuestadas": "400.00", "horas_presupuestadas_manual": false, "id_solicitud": null, "lider_id": 1,
  "etapa_actual": "Construcción y Ejecución", "estado_proyecto": "Activo", "porcentaje_avance": "42.00",
  "semaforo": "Amarillo", "semaforo_motivo": "Avance 42 % vs. 50 % esperado",
  "departamento": "Infraestructura", "es_conjunto": false, "id_proyecto_padre": null,
  "etiquetas": [ { "id_etiqueta": 3, "departamento": "Infraestructura", "nombre": "Redes", "color": "#2563eb" } ],
  "subproyectos": [] }
```

**Espacios por departamento.** Cada proyecto pertenece a `Infraestructura`, `Procesos` o `Desarrollo de Software` (`departamento`; nulo solo en proyectos antiguos sin asignar). Un **proyecto conjunto** (`es_conjunto: true`, sin departamento) agrupa un subproyecto por departamento participante (`subproyectos`, cada uno con `id_proyecto_padre`); su avance (ponderado por las horas presupuestadas, más sus tareas generales por sus horas asignadas), fechas, presupuesto, estatus y semáforo (el peor) se consolidan de ellos. Tiene **etapas propias** copiadas de una plantilla «General» (§6.4.1) que su líder avanza a mano con `PATCH /proyectos/{id}/estado` (solo `etapa_actual`); al completarse todos los subproyectos queda en la última. Puede tener **tareas generales** propias (en una de sus etapas o sin etapa; cuentan en el avance por sus horas, con la regla 0-50-100) y las tareas del conjunto y de todos sus subproyectos pueden depender entre sí (§6.7). `etapa_actual` es el nombre de una de las etapas del proyecto.

**Permisos.** Crear un proyecto: Gerente de su departamento o Administrador; un conjunto: cualquier Gerente o el Administrador. Editar, cambiar el ciclo, iniciar, planificar etapas, asignar y gestionar tareas: el líder, el Gerente de su departamento o el Administrador. En un conjunto, editarlo, moverlo en su ciclo, iniciarlo, planificar sus etapas y asignar también lo pueden hacer los Gerentes de los departamentos que participan; sus tareas generales, solo su líder o el Administrador.

**`ProyectoDetalle`** = `ProyectoRead` + `padre` (`{ id_proyecto, nombre_proyecto, lider_id }` en un subproyecto) + `empresas_impactadas` + `horas_en_tareas` (suma de horas de sus tareas, para mostrar el presupuesto restante):
```json
"empresas_impactadas": [ { "id_empresa": 1, "id_area": 2, "nivel_impacto": "Alto", "notas_impacto": null } ]
```

#### `POST /proyectos` → `201` (devuelve `ProyectoDetalle`)
Arma el proyecto de una solicitud aprobada: `id_solicitud` es **obligatorio** (`422` sin ella o si no está `Aprobada`; `409` si ya originó un proyecto). `lider_id` debe ser el `id_encargado` de la solicitud (`422`). Sus departamentos (el del proyecto o los de sus subproyectos) deben ser exactamente los de la solicitud (`422`). Permiso: su encargado (aunque sea `Usuario`) o cualquier `Gerente`, `Director` o `Administrador` (`403`). No hay creación directa.

| Campo | Tipo | Obligatorio | Notas |
| :--- | :--- | :---: | :--- |
| `nombre_proyecto` | string | sí | 1–200 |
| `objetivo` | string | sí | no vacío |
| `problema_oportunidad`, `alcance`, `fuera_de_alcance` | string | no | `""` = sin definir (también al editar) |
| `lider_id` | int | sí | usuario activo |
| `id_solicitud` | int \| null | no | ver regla 3 |
| `fecha_tentativa`, `fecha_comprometida` | date \| null | no | el fin (comprometida o, si no hay, tentativa) no puede ser anterior al registro (hoy). `fecha_registro` la fija la API al crear; `fecha_inicio` se fija con `POST /proyectos/{id}/iniciar` |
| `horas_presupuestadas` | decimal \| null | no | ≥ 0; tope para la suma de horas de las tareas. **Omitido o `null`: se calcula** con el calendario laboral (§6.8) entre `fecha_registro` y el fin; sin ambas fechas queda sin límite. Con valor: se fija a mano (`horas_presupuestadas_manual = true`) |
| `empresas_impactadas` | array | no | `[{ id_empresa, id_area, nivel_impacto, notas_impacto? }]`, sin empresas repetidas; `id_area` es obligatoria y debe pertenecer a esa empresa (`id_area` es `null` solo en proyectos anteriores) |
| `departamento` | `DepartamentoProyecto` | sí, salvo conjunto | espacio del proyecto |
| `es_conjunto` | bool | no | `true`: proyecto conjunto (sin `departamento`) |
| `subproyectos` | array | en conjunto | `[{ departamento, lider_id }]`, mínimo dos departamentos distintos. Cada subproyecto copia los textos y las fechas del conjunto |
| `etiquetas` | int[] | no | ids de etiquetas de sus departamentos (en un conjunto, cada subproyecto recibe las de su departamento) |

`etapa_actual`, `estado_proyecto` y `porcentaje_avance` no se envían: inicia `Sin Iniciar` · 0 % en la primera etapa, con una copia de la plantilla de etapas de su departamento (§6.4.1).
Errores: `404` (líder, solicitud, empresa o área inexistente); `409` solicitud ya usada; `422` líder inactivo, empresas repetidas, falta `id_area` o el área no es de esa empresa.

#### `GET /proyectos` → `200` — Portafolio
Query (todos opcionales y combinables): `departamento` (espacio: sus proyectos y los conjuntos en que participa), `semaforo`, `id_empresa`, `estado` (`EstadoProyecto`), `etapa` (nombre de la etapa actual), `lider_id`, `etiquetas` (repetible: `?etiquetas=1&etiquetas=2`, con cualquiera de ellas), `limit` (default 50, máx. 200), `offset`.
Solo devuelve proyectos de primer nivel; los conjuntos traen sus `subproyectos`. Un conjunto cumple cada filtro si lo cumple él o alguno de sus subproyectos (del departamento, si se indica).
Respuesta `{ items: ProyectoRead[], total, limit, offset }`, ordenado del más reciente al más antiguo. `total` es el conteo con los filtros aplicados (úselo para paginar).

#### `GET /proyectos/{id_proyecto}` → `200`
`ProyectoDetalle`. `404` si no existe.

#### `PATCH /proyectos/{id_proyecto}` → `200`
Campos editables: `nombre_proyecto`, `problema_oportunidad`, `objetivo`, `alcance`, `fuera_de_alcance`, `fecha_tentativa`, `fecha_comprometida`, `horas_presupuestadas`, `lider_id`, `empresas_impactadas`, `etiquetas` (reemplaza la lista) y `departamento` (solo proyectos normales: lo mueve de espacio conservando sus etapas y quitando las etiquetas del anterior). En un conjunto no se edita el presupuesto (`422`; se suma de sus subproyectos), pero sí sus **fechas tentativa y comprometida, que son propias** (no se consolidan). El líder de un subproyecto también lo cambia el coordinador de su conjunto (solo `lider_id`; `403` con otros campos). `horas_presupuestadas` con valor lo fija a mano; `null` vuelve al cálculo automático, que se rehace al cambiar las fechas. Al cambiar el presupuesto, las horas de las tareas deben seguir cabiendo (`422` si no); las **fechas del proyecto no limitan las tareas** (marcan desde dónde se cuenta el desfase). Cada cambio de `fecha_tentativa`/`fecha_comprometida` queda en el historial de fechas con `motivo_fechas` (texto), **obligatorio al mover una comprometida que ya tenía valor** (`422` «Indica el motivo del cambio de la fecha comprometida»). Las fechas sí aceptan `null` para borrarlas; el resto no. `empresas_impactadas`, si se envía, **reemplaza la lista completa** con las mismas reglas que al crear (área obligatoria y de esa empresa, sin repetidas); `[]` las quita todas. Devuelve `ProyectoDetalle`.

#### `DELETE /proyectos/{id_proyecto}` → `204`
Borrado **definitivo** del proyecto con sus etapas, asignaciones, bloqueos, hitos, retrabajos, avances, compromisos, empresas impactadas y dependencias. Si venía de una solicitud de demanda en `En Ejecución`, esta vuelve a `Aprobada` (por armar, con su encargado). Queda registrado en la bitácora. Permiso: solo Administrador (`403`). `404` si no existe. Para detener un proyecto conservando su historial, usar el estatus `Cancelado`. Un conjunto se elimina con sus subproyectos.

#### `POST /proyectos/{id}/subproyectos` → `201` · `DELETE /proyectos/{id}/subproyectos/{id_subproyecto}` → `200`
Suma (`{ departamento, lider_id }`) o quita un departamento de un conjunto; ambos devuelven el conjunto. Sumar: líder del conjunto, Administrador o el Gerente del departamento que se suma (`409` si ya participa). Quitar: líder del conjunto o Administrador, solo si el subproyecto no tiene tareas y queda al menos uno.

#### `PATCH /proyectos/{id_proyecto}/estado` → `200`
```json
{ "etapa_actual": "Pruebas y Validación", "estado_proyecto": "En Revisión" }
```
Todos los campos son opcionales, pero hay que enviar al menos uno de `etapa_actual` o `estado_proyecto`. El avance se recalcula con las tareas. `fecha_real_cierre` solo se usa al pasar a `Completado`. Aplica la regla 1 y devuelve `ProyectoDetalle`. Error `422` con el motivo (salto de etapa, estatus no permitido con la lista de válidos o proyecto ya `Completado`/`Cancelado`). En un **conjunto** solo se envía `etapa_actual` (siguiente o anterior); `estado_proyecto` da `422` porque se consolida de los subproyectos.

---

### 6.4 Etapas del proyecto

**`EtapaRead`** (copiada de la plantilla del departamento al crear el proyecto)
```json
{ "id_etapa": 1, "id_proyecto": 1, "nombre_etapa": "Construcción y Ejecución", "orden_secuencia": 3,
  "descripcion": "Se construye: …", "estados_permitidos": ["Activo", "En Revisión", "Pausado", "Cancelado"],
  "horas_estimadas": "120.00", "horas_efectivas_reales": "0.00",
  "fecha_inicio_est": null, "fecha_fin_est": null, "estado_etapa": "Activo" }
```

#### `PATCH /proyectos/{id_proyecto}/etapas/{id_etapa}` → `200`
Cuerpo (parcial): `horas_estimadas` (decimal ≥ 0, no nulo), `fecha_inicio_est`, `fecha_fin_est` (fin no puede ser anterior al inicio; `null` borra). El estatus no se edita aquí: lo sincroniza `PATCH /proyectos/{id}/estado`.
Errores: `404` proyecto o etapa (de otro proyecto); `422` fechas incoherentes.

#### `GET /proyectos/{id_proyecto}/etapas` → `200`
Arreglo de `EtapaRead` ordenado por `orden_secuencia`.

### 6.4.1 Configuración por departamento: plantillas de proyecto y etiquetas

Las edita el Gerente del departamento o el Administrador (`403` si no); cualquiera puede consultarlas. `{departamento}` es un `DepartamentoProyecto` (codificado en la URL) o, solo en plantillas, `General`: las fases del proyecto conjunto, que edita cualquier Gerente o el Administrador (su base: Inicio → Planeación → Ejecución → Integración y pruebas → Cierre).

#### Plantillas de proyecto (fases)
Cada departamento tiene varias plantillas de fases; una es la **base** (se usa si no se elige otra). Al crear un proyecto normal se indica `id_plantilla`; en un conjunto, `id_plantilla` es una plantilla `General` y cada `subproyectos[].id_plantilla` la de su departamento (también en `POST /proyectos/{id}/subproyectos`). La plantilla debe ser del departamento (`422` si no). El proyecto copia las etapas y guarda `id_plantilla_proyecto`: editar o borrar la plantilla no lo afecta.

| Endpoint | Descripción |
|---|---|
| `GET /departamentos/{d}/plantillas` | `[{ id_plantilla_proyecto, departamento, nombre, descripcion, es_base, etapas, proyectos }]`, la base primero. Si el departamento no tiene, se crea la base con las macro-etapas. |
| `POST /departamentos/{d}/plantillas` | `{ nombre, descripcion?, etapas? \| copiar_de? }`: con etapas propias o copiando las de otra (por omisión, la base). Nombre único por departamento (`409`). |
| `PATCH /plantillas/{id}` | `{ nombre?, descripcion?, etapas? }` (etapas reemplaza la lista). |
| `POST /plantillas/{id}/base` | La vuelve la base de su departamento. |
| `DELETE /plantillas/{id}` | No la base (`422`). |

#### `GET|PUT /departamentos/{departamento}/etapas` → `200`
Compatibilidad: las etapas de la plantilla **base** `[{ departamento, orden, nombre, descripcion, estados_permitidos }]`. `PUT { "etapas": [{ nombre, descripcion? }] }` reemplaza la lista de la base (1–12, nombres únicos); solo afecta a los proyectos que se creen después. Los `estados_permitidos` no se configuran (desde 0041): `Activo`, `En Revisión`, `Pausado` y `Cancelado` en todas las etapas, `Sin Iniciar` además en la primera y `Completado` en la última; las etapas de conjuntos (`General`) solo llevan los fijos. Cada etapa pesa en el avance según sus horas estimadas (igual si alguna no tiene); cada tarea, según sus horas, y cuenta 0 % pendiente, 50 % iniciada y 100 % finalizada.

#### `GET /etiquetas?departamento=` · `POST /departamentos/{departamento}/etiquetas` · `PATCH|DELETE /etiquetas/{id}`
Etiqueta `{ id_etiqueta, departamento, nombre, color }` (`color` hexadecimal `#rrggbb`, nombre único por departamento sin distinguir mayúsculas: `409`). Al eliminarla se quita de los proyectos.

---

#### `POST /proyectos/{id_proyecto}/iniciar` → `200`
Sin cuerpo. Fija `fecha_inicio` en hoy y deja el proyecto `Activo`. Permiso: quien gestiona el proyecto (`403`). En un conjunto inicia todos sus subproyectos `Sin Iniciar`; su estatus e inicio se consolidan de ellos. `422` si es un subproyecto (inicia con su general), si ya no está `Sin Iniciar` o si el conjunto no tiene subproyectos por iniciar. Si quien lo gestiona lo arranca por otra vía (mueve una tarea o cambia de ciclo), el inicio se fija igual y, en un subproyecto, arrancan también los demás de su conjunto; regresar a `Sin Iniciar` lo borra. Un subproyecto agregado a un conjunto ya iniciado arranca al crearse.

### 6.5 Asignación de recursos

**`AsignacionRead`**
```json
{ "id_asignacion": 1, "id_proyecto": 1, "id_usuario": 2,
  "perfil_requerido": "Backend", "horas_en_tareas": "64.00" }
```
La asignación solo dice quién participa en el proyecto y con qué rol; no lleva etapa, horas ni dedicación. `horas_en_tareas`: horas estimadas de las tareas de esa persona en el proyecto (todas, incluidas las finalizadas); el costo se estima con ellas.

#### `POST /proyectos/{id_proyecto}/asignaciones` → `201`
| Campo | Tipo | Reglas |
| :--- | :--- | :--- |
| `id_usuario` | int | recurso activo |
| `perfil_requerido` | string | 1–100 caracteres, texto libre (rol desempeñado) |

Permiso: líder del proyecto, Gerentes o Administrador (`403`). El frontend muestra la carga actual de la persona en el periodo para decidir. Errores: `404` proyecto; `409` usuario ya asignado al proyecto; `422` usuario inactivo o proyecto `Completado`/`Cancelado`.

#### `GET /proyectos/{id_proyecto}/asignaciones/candidatos/{id_usuario}/proyectos` → `200`
Proyectos abiertos (ni `Completado` ni `Cancelado`) en los que participa la persona, de **cualquier departamento**, con el formato de `GET /usuarios/{id}/asignaciones`. Es la única lectura que no acota la visibilidad: solo la puede usar quien puede asignar en ese proyecto (`403`). `404` si no existe el proyecto o la persona.

#### `GET /proyectos/{id_proyecto}/asignaciones` → `200`
Arreglo de `AsignacionRead`.

---

### 6.6 Bloqueos y desfases

**Modelo.** Un bloqueo es un periodo en que una **tarea** (o, sin tarea, una etapa) no pudo avanzar. No cambia el estatus de la tarea: solo la marca y cuenta tiempo. Tres conceptos separados:
- **Bloqueo** (este recurso): causa, origen (`DTI`/`Cliente`/`Tercero`), quién lo destraba, compromiso de solución; abierto → resuelto.
- **Bloqueo automático** (`automatico: true`, causa `Dependencia Interna`): el sistema lo abre cuando una tarea `Pendiente` llega a su fecha de inicio con dependencias sin terminar (también entre subproyectos de un conjunto) y lo cierra cuando termina la última (fin = su `fecha_finalizacion`). No se crea, edita, cierra ni borra a mano (`422`). Se sincroniza al consultar tareas o bloqueos y tras cada cambio de tareas.
- **Desfase** (§6.7): días hábiles entre la fecha límite original (línea base) de la tarea y la real; se explica con sus reprogramaciones.

**Tiempo hábil.** Con el calendario laboral (§6.8) y la zona horaria de la empresa (`ZONA_HORARIA`, por defecto `America/Mexico_City`): de cada día hábil que toca el bloqueo cuentan las horas cubiertas, hasta la jornada de ese día; `dias_impacto` = Σ horas / jornada. Domingos, sábados sin horas y días inactivos no cuentan. Los bloqueos de una misma tarea se **unen** antes de sumar (dos simultáneos no cuentan doble). Un bloqueo abierto devuelve su tiempo hasta ahora.

**Permisos.** Reportar, editar y resolver: la persona asignada a la tarea o quien gestiona el proyecto (bloqueos de etapa: solo quien gestiona). Eliminar (registros equivocados): quien gestiona. Todo queda en la bitácora de la tarea (o del proyecto, si no tiene tarea) y aparece en su línea de tiempo.

**`BloqueoRead`**
```json
{ "id_bloqueo": 1, "id_proyecto": 1, "nombre_proyecto": "Portal", "id_etapa": 1, "nombre_etapa": "Diseño",
  "id_tarea": 4, "titulo_tarea": "Levantar requerimientos", "id_usuario_tarea": 2, "nombre_usuario_tarea": "Ana López",
  "causa_raiz": "Espera del Cliente", "responsable_origen": "Cliente", "descripcion": "Sin respuesta del área usuaria",
  "responsable_resolucion": "Gerencia de Compras", "fecha_compromiso": "2026-10-03", "compromiso_vencido": false,
  "nota_resolucion": "Enviaron la información", "automatico": false, "reportado_por_nombre": "Ana López",
  "fecha_inicio_bloqueo": "2026-10-01T08:00:00Z", "fecha_fin_bloqueo": "2026-10-03T20:00:00Z",
  "dias_impacto": "2.40", "horas_impacto": "21.60" }
```

#### `POST /bloqueos` → `201`
| Campo | Tipo | Obligatorio | Notas |
| :--- | :--- | :---: | :--- |
| `id_tarea` | int | sí, salvo bloqueo de etapa | tarea de proyecto no finalizada; su proyecto y etapa se toman de ella |
| `id_proyecto`, `id_etapa` | int | solo sin tarea | bloqueo que afecta a toda una etapa |
| `causa_raiz` | `CausaRaiz` | sí | no `Dependencia Interna` (la registra el sistema) |
| `responsable_origen` | `ResponsableOrigen` | sí | de quién depende destrabarlo |
| `descripcion` | string | no | qué está pasando |
| `responsable_resolucion` | string | no | quién lo destraba (persona, área o empresa) |
| `fecha_compromiso` | date | no | para cuándo se comprometió la solución (`compromiso_vencido` si pasa abierto) |
| `fecha_inicio_bloqueo` | datetime con zona | no | default: ahora; no en el futuro |
| `fecha_fin_bloqueo` | datetime con zona | no | si se envía, nace resuelto |

Errores: `403`; `404` tarea, proyecto o etapa; `422` tarea finalizada o recurrente, proyecto cerrado, fechas incoherentes.

#### `GET /bloqueos` → `200`
Query: `id_proyecto` (un conjunto incluye sus subproyectos), `departamento`, `id_etapa`, `id_tarea`, `causa_raiz`, `responsable_origen`, `abierto`, `automatico`, `limit` (máx. 200), `offset`. Abiertos primero, luego del más reciente al más antiguo.

#### `GET /bloqueos/resumen` → `200`
Query: `id_proyecto` | `departamento` (ninguno = portafolio), `desde`, `hasta` (acotan el tiempo de bloqueo). Devuelve `abiertos`, `abiertos_automaticos`, `compromisos_vencidos`, `tareas_bloqueadas`, `bloqueos_periodo`, `dias_bloqueo`/`horas_bloqueo` (suma por tarea, bloqueos unidos), `promedio_resolucion_dias`, `por_causa` y `por_origen` (`[{clave, bloqueos, dias}]`), `por_proyecto` (`abiertos`, `dias`, `desfase_dias`), `desfase` y `tareas_con_desfase` (las 15 más atrasadas).
`desfase.total` (Σ de los desfases positivos) = `por_bloqueo` (días que se movieron fechas límite por un bloqueo, por su origen) + `reprogramado_sin_bloqueo` + `ejecucion` (término real, o hoy si sigue vencida, contra la fecha límite vigente; negativo si terminó antes).

#### `GET /bloqueos/{id_bloqueo}` → `200`
`404` si no existe.

#### `PATCH /bloqueos/{id_bloqueo}` → `200`
Editables: `causa_raiz`, `responsable_origen`, `descripcion`, `responsable_resolucion`, `fecha_compromiso`, `nota_resolucion`, `fecha_inicio_bloqueo`, `fecha_fin_bloqueo` (con fin recalcula la duración). Errores: `403`; `404`; `422` automático, fechas incoherentes o campos obligatorios en `null`.

#### `POST /bloqueos/{id_bloqueo}/cerrar` → `200`
Cuerpo opcional: `{ "fecha_fin_bloqueo": "…", "nota_resolucion": "Cómo se resolvió" }` (fin por defecto: ahora). Fija `dias_impacto` y `horas_impacto`. `422` si ya estaba resuelto, es automático o el fin es anterior al inicio.

#### `DELETE /bloqueos/{id_bloqueo}` → `204`
Solo registros equivocados (quien gestiona el proyecto); un bloqueo real se resuelve. `422` si es automático.

---

### 6.7 Tareas

**`TareaRead`**
```json
{ "id_tarea": 1, "id_proyecto": 1, "nombre_proyecto": "Portal", "estado_proyecto": "Activo",
  "departamento": "Desarrollo de Software", "id_proyecto_padre": null, "id_etapa": 3, "nombre_etapa": "Construcción y Ejecución", "orden_etapa": 3,
  "id_usuario": 2, "nombre_usuario": "Ana López", "titulo": "Maquetar login", "descripcion": null,
  "horas_asignadas": "6.00", "horas_reales": null, "fecha_inicio": "2026-10-20", "fecha_fin": "2026-10-22",
  "estado": "En progreso", "fecha_creacion": "2026-10-19T18:00:00Z", "fecha_finalizacion": null,
  "num_comentarios": 0, "bloqueada": false,
  "dependencias": [{ "id_tarea": 4, "titulo": "Definir diseño", "estado": "Finalizado",
                    "id_proyecto": 1, "nombre_proyecto": "Portal", "departamento": "Desarrollo de Software" }],
  "dependientes": [{ "id_tarea": 9, "titulo": "Pruebas de login", "estado": "Pendiente",
                    "id_proyecto": 7, "nombre_proyecto": "Portal", "departamento": "Infraestructura" }] }
```
**Seguimiento** (tareas de proyecto): `fecha_inicio_base`/`fecha_fin_base` (línea base, fijada al crearla), `desfase_dias` (días hábiles de la fecha límite original a la real: su finalización o, si sigue abierta, la vigente u hoy si ya venció; positivo = atraso), `num_reprogramaciones`, `dias_bloqueada`/`horas_bloqueada` (tiempo hábil con algún bloqueo), `bloqueo_abierto` (`{id_bloqueo, causa_raiz, automatico, descripcion, desde, dias}` o null) y `periodos_bloqueo` (`[{inicio, fin, automatico, causa_raiz}]`, para el cronograma).

`departamento` es el del proyecto de la tarea (null en las generales de un conjunto y en las recurrentes); `id_proyecto_padre`, el conjunto al que pertenece su proyecto si es un subproyecto. Las tareas relacionadas traen su proyecto y departamento para identificar las de otra parte del conjunto.

**Proyectos conjuntos.** Sus tareas propias (**generales**, p. ej. de coordinación) van en una de las etapas del conjunto o con `id_etapa: null`; no consumen presupuesto ni cuentan en el avance (que se consolida de los subproyectos) y las gestiona su líder o el Administrador; su responsable debe ser líder o tener una asignación en alguno de los subproyectos. Las dependencias pueden cruzar entre el conjunto y cualquiera de sus subproyectos (no con proyectos ajenos); los ciclos se validan en todo el conjunto. En comentarios se puede mencionar a cualquier persona del conjunto.

#### `POST /proyectos/{id_proyecto}/tareas` → `201`
| Campo | Tipo | Obligatorio | Notas |
| :--- | :--- | :---: | :--- |
| `titulo` | string | sí | 1–200 |
| `descripcion` | string \| null | no | |
| `id_etapa` | int \| null | sí, salvo conjunto | etapa del mismo proyecto; en un conjunto, `null` (`422` si se envía) |
| `id_usuario` | int | sí | persona activa **con una asignación en el proyecto** (ser líder no basta); en un conjunto, asignada en algún subproyecto o líder del conjunto o de un subproyecto |
| `horas_asignadas` | decimal | sí | ≥ 0; la suma de las tareas del proyecto no puede exceder `horas_presupuestadas` (no aplica en un conjunto) |
| `fecha_inicio`, `fecha_fin` | date | sí | con ellas se reparte la carga semanal de la persona; fin no anterior al inicio. Las fechas del proyecto **no las limitan**: pasar de ellas cuenta como desfase |
| `estado` | `EstadoTarea` | no | default `Pendiente` |
| `dependencias` | int[] | no | tareas **del mismo proyecto** (en un conjunto o subproyecto, de cualquier parte del conjunto) que deben estar `Finalizado` antes de que esta salga de `Pendiente`; sin autodependencia ni ciclos (directos o indirectos) |

Permiso: líder del proyecto, Gerentes o Administrador (`403`). Errores: `404` proyecto, etapa o usuario; `422` persona inactiva o ajena al proyecto, fechas incoherentes o fuera del proyecto, presupuesto de horas excedido o proyecto `Completado`/`Cancelado`.

#### `GET /proyectos/{id_proyecto}/tareas` → `200`
Query opcional: `id_etapa`, `id_usuario`, `estado`. Ordenadas por fecha límite. En un conjunto devuelve la **vista general**: sus tareas generales y las de todos sus subproyectos (que se editan en el subproyecto).

#### `GET /tareas` → `200`
Tareas de una persona en todos sus proyectos. Sin `id_usuario`, las de quien consulta (vacío si la sesión no está ligada a una persona del Equipo). Ver las de otra persona: solo Gerentes y Administrador (`403`). Query opcional: `estado`.

#### `PATCH /tareas/{id_tarea}` → `200`
Cuerpo parcial con los campos de alta (las fechas no aceptan `null`), más `horas_reales` (≥ 0 o `null` para borrarlas; solo en tareas `Finalizado`, si no `422`). La **persona asignada** solo puede cambiar `estado` (mover la tarjeta en el kanban) y `horas_reales`, y no puede sacar la tarea de `Pendiente` mientras el proyecto siga `Sin Iniciar` (`422`); el líder, Gerentes y Administrador pueden cambiar todo. `dependencias` reemplaza la lista completa (solo quien gestiona). **Regla de dependencias:** la tarea solo puede pasar a `En progreso`, `En revisión` o `Finalizado` si todas sus dependencias están `Finalizado` (`422` que lista las pendientes); `bloqueada: true` indica que aún no puede. Agregar una dependencia a una tarea ya iniciada no la regresa a `Pendiente`. Pasar a `Finalizado` registra `fecha_finalizacion` y recalcula el avance (regla 1), lo que puede hacer avanzar la etapa o completar el proyecto. Errores: `403`; `404`; `422` como en el alta.

**Reprogramaciones y línea base.** Todo cambio de `fecha_inicio`/`fecha_fin` de una tarea de proyecto queda como reprogramación con su desfase en días hábiles. **Retrasar la fecha límite exige `motivo_cambio`** (`422` si falta); `id_bloqueo_causa` (opcional, un bloqueo de la tarea) atribuye el cambio a ese bloqueo.

#### `GET /tareas/{id_tarea}/reprogramaciones` → `200`
`[{ id_reprogramacion, fecha, actor_nombre, inicio_antes, inicio_despues, fin_antes, fin_despues, dias_habiles, motivo, id_bloqueo, causa_bloqueo, es_linea_base }]`, del más reciente al más antiguo.

#### `POST /tareas/{id_tarea}/linea-base` → `200`
`{ "motivo": "Cambio de alcance acordado" }`. Las fechas vigentes pasan a ser el plan original; el desfase se mide desde ahí y solo cuentan las reprogramaciones posteriores. Solo quien gestiona el proyecto. Devuelve `TareaRead`.

#### `DELETE /tareas/{id_tarea}` → `204`
Solo líder, Gerentes o Administrador. Recalcula el avance y elimina sus dependencias (las tareas que la esperaban quedan libres).

#### Trazabilidad, comentarios y menciones

Cada alta, edición, movimiento y baja de una tarea queda en la bitácora (`entidad = "tarea"`) con quién, cuándo y un `resumen` legible (p. ej. `Movida de «En progreso» a «Finalizado»`, `Responsable: Ana → Luis`, `Ahora depende de «Diseño»`). Una edición sin cambios reales no se registra. `TareaRead` incluye `num_comentarios`.

- `GET /tareas/{id_tarea}/actividad` → `EventoTarea[]` del más antiguo al más reciente: `{ tipo: "cambio" | "comentario", fecha, id_actor, actor_nombre, accion?, resumen?, cambios?, id_comentario?, texto?, menciones: [{ id_usuario, nombre }] }`.
- `GET /proyectos/{id_proyecto}/involucrados` → personas activas que se pueden mencionar: líder y quienes tienen asignación (`{ id_usuario, nombre, es_lider }`).
- `POST /tareas/{id_tarea}/comentarios` → `201` `EventoTarea`. Cuerpo `{ texto (1–4000), menciones: [id_usuario] }`. Comentan las personas del proyecto, Gerentes y Administrador (`403`); solo se puede mencionar a involucrados (`422`). Mencionarse a sí mismo no notifica; los ids repetidos cuentan una vez.
- `DELETE /comentarios/{id_comentario}` → `204`. Autor, Gerentes o Administrador.

**Notificaciones** (cada mención es una):
- `GET /notificaciones?solo_no_leidas=&limit=` → `{ no_leidas, items: [{ id_mencion, leida, fecha, autor_nombre, texto, id_tarea, titulo_tarea, id_proyecto, nombre_proyecto }] }` de quien consulta (vacío si la sesión no está ligada a una persona).
- `POST /notificaciones/{id_mencion}/leer` y `POST /notificaciones/solicitudes/{id_aviso}/leer` → `204` (solo las propias; `404` si no). `POST /notificaciones/leer-todas` → `204` (menciones y avisos).
- Al registrar una solicitud, cada `Gerente` y `Administrador` activo (también si la registró) recibe un aviso. Si es un aviso, viene `id_aviso`, `id_solicitud` y `texto` con su título (sin datos de tarea). Se marcan leídos para todos al aprobarla o rechazarla. Al aprobarla, el encargado recibe uno `tipo_aviso: "Asignada"`, que queda leído al armarse el proyecto, al rechazarse o si cambia de encargado.

---

### 6.8 Configuración (calendario laboral)

Calcula las horas presupuestadas de los proyectos: Σ horas de cada día entre el inicio y el fin del proyecto (ambos incluidos): lunes a viernes `horas_entre_semana`, sábado `horas_sabado` (0 = no cuenta), domingo nunca, y los `dias_inactivos` no cuentan. Por defecto: 8 h y 5 h, sin días desactivados.

**`ConfiguracionLaboral`**
```json
{ "horas_entre_semana": "8", "horas_sabado": "5", "dias_inactivos": ["2026-12-25", "2026-12-26"] }
```

#### `GET /configuracion` → `200`
#### `PUT /configuracion` → `200`
Cuerpo: `ConfiguracionLaboral` completo (horas entre 0 y 24; `dias_inactivos` cualquier fecha, se ordenan y deduplican). Solo Administrador (`403`). Recalcula el presupuesto de los proyectos abiertos en cálculo automático y devuelve además `proyectos_recalculados` y `proyectos_excedidos` (los que quedaron con más horas en tareas que presupuesto; no se bloquea).

#### `GET /configuracion/horas-laborales?desde=&hasta=` → `200`
`{ "desde", "hasta", "horas", "dias_laborables" }` según el calendario vigente. Para mostrar el cálculo antes de guardar un proyecto.

---

## 7. Flujos típicos para el frontend

**Alta inicial de datos maestros:** `POST /empresas` → `POST /areas`; `GET /puestos` (o `POST /puestos`) → `POST /usuarios` (líder y recursos).

**Crear y planificar un proyecto:**
1. `GET /usuarios?activo=true` (cualquier persona activa puede liderar) y `GET /empresas` para poblar los selectores.
2. `POST /demanda`, `POST /demanda/{id}/aprobar` con `id_encargado` y, para armarlo, `POST /proyectos` con `id_solicitud`, el encargado como `lider_id` y empresas impactadas.
3. `PATCH /proyectos/{id}/etapas/{id_etapa}` para planificar horas y fechas de cada etapa.
4. `POST /proyectos/{id}/asignaciones` por cada recurso.
5. `POST /proyectos/{id}/tareas` por cada tarea de cada etapa.
6. Cada persona mueve sus tareas con `PATCH /tareas/{id}` (`GET /tareas` para su tablero); al finalizar las de la etapa actual el proyecto avanza solo. `PATCH /proyectos/{id}/estado` queda para regresar de etapa, avanzar una etapa sin tareas o cambiar el estatus.

**Tablero de portafolio:** `GET /proyectos?semaforo=Rojo&id_empresa=1&limit=50&offset=0`; para el conteo por semáforo, una llamada por valor leyendo solo `total` (con `limit=1`).

**Gestión de bloqueos de un proyecto:** `GET /bloqueos?id_proyecto=1&abierto=true` para los activos; `POST /bloqueos` al reportar uno; `POST /bloqueos/{id}/cerrar` al resolverlo.

---

## 8. Funcionalidad pendiente (sin endpoints todavía)

Ninguna: las tablas sin uso (retrabajo, compromisos del cliente, dependencias entre proyectos, evaluación financiera guardada, actualizaciones de avance, realización de valor) se eliminaron en la migración 0031; demanda, business case, beneficios y estatus se exponen en la sección 6.17.

---

### 6.10 Tareas recurrentes (operación)

Operación del día a día que no es un proyecto. Una **tarea recurrente** (`Diaria`, `Semanal` o `Mensual`) pertenece a una persona y genera una `Tarea` por periodo: cada día laborable del calendario (§6.8), cada semana (lunes → su último día laborable) o cada mes (día 1 → su último día laborable). Las tareas generadas son tareas normales (`TareaRead` con `id_proyecto`/`id_etapa` en null y `id_recurrente`, `frecuencia`, `periodo`, `etiquetas`): kanban, horas reales, comentarios y menciones (`GET /tareas/{id}/involucrados`), sin etapa ni dependencias. Se generan al llegar su periodo (al consultar tareas o capacidad); los futuros se proyectan en la capacidad de **operación** = capacidad semanal × (100 − `porcentaje_proyectos`), que `GET /capacidad` devuelve aparte (`capacidad_operacion`, `horas_operacion_disponibles`, `horas_operacion_asignadas`, `utilizacion_operacion`).

Permisos: cada quien gestiona las suyas; el Gerente, las de su departamento; el Administrador, todas (y así se filtra lo que cada quien ve).

| Endpoint | Notas |
| :--- | :--- |
| `GET /tareas-recurrentes/tareas` | Panel: tareas generadas. Query: `id_usuario`, `departamento`, `frecuencia`, `etiquetas` (repetible), `estado`, `id_recurrente`, `desde`/`hasta` (traslape con sus fechas), `vencidas`. Máx. 500 |
| `GET /tareas-recurrentes` | Plantillas (+ `tareas_abiertas`). Query: `id_usuario`, `departamento`, `frecuencia`, `activa`, `etiquetas` |
| `POST /tareas-recurrentes` | `{ titulo, descripcion?, id_usuario, frecuencia, horas_por_periodo, fecha_inicio (≤ 31 días atrás), fecha_fin?, etiquetas? }` (etiquetas del departamento del responsable). Genera de inmediato los periodos ya llegados |
| `PATCH /tareas-recurrentes/{id}` | Aplica a las tareas futuras. `activa: false` la pausa; al reanudarla se retoma en el periodo actual |
| `DELETE /tareas-recurrentes/{id}` | Borra la plantilla **con todas sus tareas**; para conservarlas, pausarla |
| `PATCH` / `DELETE /tareas/{id}` | En una tarea generada: editarla o quitar solo ese periodo (no se vuelve a generar) |

**Soportes.** Eventos que no se pueden planear (un incidente, una solicitud al momento): se registran cuando ocurren, con las horas que tomaron. Son tareas de operación como las recurrentes (`TareaRead` con `soporte: true`, `id_empresa`, `nombre_empresa`, `id_area`, `nombre_area`; sin proyecto, plantilla ni periodo), con los mismos permisos, y aparecen en `GET /tareas` (Mis tareas). Sus horas quedan en el registro del día en que ocurrió; los abiertos cuentan en la carga de operación y en los reportes son `tipo = "Soporte"`, con la dimensión `empresa` (empresa atendida).

| Endpoint | Notas |
| :--- | :--- |
| `POST /tareas/soporte` | `{ titulo, descripcion?, id_usuario? (por defecto quien registra), id_empresa (activa), id_area? (de esa empresa), fecha (hoy o antes), horas (0–24], resuelto = true }`. Resuelto: `Finalizado` ese día. Si no: `En progreso` con fecha límite hoy. `422` si la persona pasaría de 24 h registradas ese día |
| `PATCH` / `DELETE /tareas/{id}` | Editarlo (además `id_empresa` e `id_area`, solo en soportes; cambiar la empresa sin indicar área quita la anterior) o eliminarlo con sus horas |

### 6.11 Equipos de trabajo (workspaces)

Agrupan a personas de **cualquier departamento** y los proyectos que atienden (p. ej. Servicios Corporativos en Software, Combustibles). **Solo organizan** (filtros y métricas): los permisos siguen por rol y departamento. Una persona puede estar en varios equipos; un proyecto pertenece a uno o a ninguno (`proyecto.id_equipo_trabajo`), y un subproyecto siempre al de su conjunto (cambiarlo en el subproyecto da `422`; cambiarlo en el conjunto lo aplica a todos).

**`EquipoTrabajoRead`**
```json
{ "id_equipo_trabajo": 1, "nombre": "Servicios Corporativos en Software", "descripcion": "Proyectos del corporativo",
  "color": "#2563eb", "fecha_creacion": "2026-10-22T18:00:00Z",
  "miembros": [{ "id_usuario": 2, "nombre": "Ana López", "departamento": "Desarrollo de Software" }],
  "proyectos": 5, "proyectos_abiertos": 3, "proyectos_en_riesgo": 1, "bloqueos_abiertos": 2 }
```

| Método y ruta | Descripción |
| :--- | :--- |
| `GET /equipos-trabajo` | Todos (query `id_usuario`: solo los de esa persona), con personas y conteos (`proyectos` cuenta un conjunto una vez). |
| `POST /equipos-trabajo` | `{ nombre, descripcion?, color (#rrggbb), miembros: [ids] }`. Nombre único sin distinguir mayúsculas (`409`). Gerentes o Administrador. |
| `GET /equipos-trabajo/{id}` | Uno. |
| `PATCH /equipos-trabajo/{id}` | Campos parciales; `miembros` reemplaza la lista. Gerentes o Administrador. |
| `DELETE /equipos-trabajo/{id}` | Sus proyectos quedan sin equipo; las personas no cambian. Gerentes o Administrador. |

Filtro `id_equipo_trabajo` en `GET /proyectos`, `GET /bloqueos` y `GET /bloqueos/resumen`; `ProyectoCreate`/`ProyectoUpdate` aceptan `id_equipo_trabajo` (null = sin equipo) y `TareaRead` lo incluye (el de su proyecto). Los cambios quedan en la bitácora (`entidad = "equipo_trabajo"`).


### 6.12 Asistente de IA (`/asistente`)

#### `POST /asistente/token` → `200` `{token, expira}`
Token de **solo lectura** para que el agente (Google ADK) consulte la API en nombre de quien pregunta. Características:
- Dura `ASISTENTE_TOKEN_MINUTOS` (15).
- Solo admite `GET` sobre `/sesion`, `/perfil`, `/usuarios`, `/proyectos` (incluye finanzas, pronóstico, riesgos, cambios, estatus, hitos, proveedores y cierre), `/tareas`, `/bloqueos`, `/capacidad`, `/equipos-trabajo`, `/horas`, `/demanda`, `/portafolio`, `/departamentos` y `/asistente/senales`; lo demás responde `403`.
- Respeta la visibilidad por rol (§2.5).
- No se puede pedir con otro token del asistente.

Para pruebas locales: `docker compose exec api python -m app.cli.token_asistente <correo>`.

#### `POST /asistente/chat` `{mensaje, id_conversacion?}` → `200` NDJSON
Pregunta al asistente; la respuesta llega por partes, una línea JSON por evento:
- `{"tipo":"sesion","id"}`: identificador de la conversación; se reenvía para continuarla;
- `{"tipo":"estado","texto"}`: qué está consultando;
- `{"tipo":"texto","delta"}`: fragmento de la respuesta;
- `{"tipo":"final","texto"}`: texto completo; reemplaza los fragmentos;
- `{"tipo":"fin"}` o `{"tipo":"error","mensaje"}`.

Cada pregunta lleva al agente (`ASISTENTE_URL`, con la clave compartida `ASISTENTE_CLAVE`) un token nuevo de solo lectura de quien pregunta; el navegador nunca lo ve. Límite: `ASISTENTE_MAX_PREGUNTAS` (30) por persona cada 10 minutos (`429`). Sin `ASISTENTE_URL` → `503`. `GET /sesion` incluye `asistente_disponible`.

#### `GET /asistente/senales` → `200` `SenalesAsistente`
`{generado, alcance, senales: [{tipo, severidad: alta|media, titulo, detalle, id_proyecto?, id_tarea?, id_usuario?, enlace?}]}`. Son hechos calculados con reglas dentro de lo visible para la persona, ordenados por severidad:

| `tipo` | Qué detecta | Severidad alta si |
| :--- | :--- | :--- |
| `proyecto_en_riesgo` | Proyecto con semáforo rojo o amarillo | El semáforo es rojo |
| `tarea_vencida` | Tarea abierta después de su fecha límite | Lleva más de 3 días vencida |
| `bloqueo_abierto` | Bloqueo reportado que sigue abierto | Lleva más de 3 días hábiles, o su compromiso ya venció |
| `espera_dependencia` | Tarea que espera a que otras terminen | — |
| `desfase` | Tarea con 5 o más días hábiles de atraso contra el plan | El atraso llega a 10 días hábiles |
| `sobrecarga` | Persona con más de 100 % de carga esta semana; quien gestiona ve a su gente, los demás solo su propia carga | La carga pasa de 120 % |
| `costo_en_riesgo` | Proyecto con semáforo de costo amarillo o rojo | El semáforo de costo es rojo |
| `fin_proyectado_tarde` | El fin actual queda después del plan inicial (mismo `desfase_dias` de la tabla) | Más de 10 días hábiles tarde |
| `riesgo_alto` | Riesgo abierto de severidad ≥ 15 o con revisión vencida | Severidad ≥ 15 |
| `decision_pendiente` | Cambio propuesto o entregable por validar | Quien consulta es quien decide (el Product Owner, o quien gestiona si es externo) |
| `estatus_faltante` | Proyecto de primer nivel que lidera sin reporte de estatus esta semana | — |
| `horas_sin_registrar` | Tiene tareas iniciadas y no registró horas en los días ya transcurridos de la semana | — |

### 6.13 Reportes y dashboards (`/reportes`)

Dashboards gerenciales armados por cada persona sobre un **catálogo de métricas**. Solo **Gerentes y Administrador** (los demás, `403`).

- **Alcance**: el Administrador (y un Gerente de Dirección) ve toda la DTI y puede acotar con `departamento`; un Gerente ve **solo su departamento**, mande lo que mande en `departamento`.
- **Fuentes**: `proyectos` (los conjuntos no cuentan; cuentan sus subproyectos), `tareas` (de proyecto y de operación; las de operación, en el departamento de la persona), `bloqueos` y `carga` (persona × semana, con las reglas de `GET /capacidad`). Cada una declara **dimensiones** (agrupar/filtrar) y **medidas** (`conteo`, `suma`, `promedio`, `razon` = 100·Σa/Σb, `distintos`). Solo las medidas `aditiva` (conteo y suma) se pueden apilar o repartir en una dona.
- **Periodo** (`desde`/`hasta`): cada fuente lo aplica a su manera (`FuenteInfo.periodo`); `carga` sin periodo = esta semana y las 7 siguientes (máx. 26).
- Las dimensiones sin valores fijos (persona, proyecto, líder…) se limitan a `limite` grupos; el resto se junta en «Otros» (recalculado, no sumado).

| Método y ruta | Descripción |
| :--- | :--- |
| `GET /reportes/catalogo` | `{ alcance: { global, departamento, departamentos }, fuentes: [{ id, etiqueta, descripcion, periodo, dimensiones: [{ id, etiqueta, valores, temporal, admite_serie }], medidas: [{ id, etiqueta, unidad (n·h·%·d), descripcion, aditiva }] }] }` |
| `POST /reportes/consulta` | `{ fuente, medidas: [1–6], agrupar_por?, serie?, filtros: { dimension: [valores] }, limite, departamento?, id_equipo_trabajo?, desde?, hasta? }` → `{ medidas, totales, grupos, series, filas: [{ grupo, serie, valores }], recortado, filas_origen }`. La serie solo acepta dimensiones con ≤8 valores fijos. |
| `GET /reportes/dashboards` | `{ dashboards (propios), plantillas }`. La primera vez copia la plantilla general como «Mi dashboard» (predeterminado). |
| `POST /reportes/dashboards` | `{ nombre, descripcion?, id_origen? (plantilla o propio a copiar), widgets?, filtros?, plantilla? (solo Administrador) }` |
| `PATCH /reportes/dashboards/{id}` | Parcial; `widgets` reemplaza la lista (máx. 40, validada contra el catálogo); `predeterminado: true` desmarca los demás. Plantillas: solo Administrador. |
| `POST /reportes/dashboards/{id}/restablecer` | Vuelve a los widgets y filtros de su plantilla. |
| `DELETE /reportes/dashboards/{id}` | Debe quedar al menos una plantilla. Los dashboards de otra persona responden `404`. |

**`Widget`**: `{ id, titulo, descripcion?, tipo: kpi|barras|columnas|apiladas (100%)|linea|dona|tabla, ancho: 2–12 (columnas de 12), alto?: 120–1200 px (null = según contenido), consulta: { fuente, medidas, agrupar_por, serie, filtros, limite } }`. **`FiltrosDashboard`**: `{ departamento?, id_equipo_trabajo?, periodo: todo|mes|trimestre|anio|30d|90d|personalizado, desde?, hasta? }` (la app convierte el periodo en fechas al consultar).

### 6.14 Envíos a Google Chat (`/envios`)

Se envía siempre el **dashboard completo como informe PDF** (mismo orden y ancho de los widgets que en la app; gráficas con la paleta de la app; tablas a todo lo ancho continúan en la página siguiente), con los filtros guardados del dashboard y **el alcance de quien envía** (en los programados, el de su dueño al momento del envío). Google Chat no acepta adjuntos por webhook: el PDF se publica en `GET /informes/{token}` (sin sesión; token aleatorio que vence a los `INFORMES_DIAS` días, por defecto 30; la base del enlace es `API_URL_PUBLICA`) y al espacio llega una tarjeta con los indicadores del dashboard y los botones «Descargar informe (PDF)» y «Abrir en la app» (si `APP_URL` está definida).

| Método y ruta | Descripción |
| :--- | :--- |
| `GET /envios/canales` | `[{ id_canal, nombre, espacio, fecha_creacion }]`; la URL del webhook nunca se devuelve. Gerentes y Administrador. |
| `POST /envios/canales` | `{ nombre, webhook_url }`. Solo `https://chat.googleapis.com/v1/spaces/…/messages?key=…&token=…` (`422` si no). Solo Administrador. |
| `PATCH` / `DELETE /envios/canales/{id}` | Solo Administrador. Borrar un canal borra sus envíos programados. |
| `POST /envios/canales/{id}/probar` | Publica un mensaje de prueba → `ResultadoEnvio`. |
| `POST /envios/ahora` | `{ id_dashboard, id_canal }` → `{ enviado, widgets, error, fecha, enlace }`. Un error de Google Chat no es un error HTTP: viene en `error`. |
| `GET /envios` | Programados propios (Administrador: todos), con `programa` en palabras, `proximo_envio`, `ultimo_envio` y `ultimo_error`. |
| `POST /envios` | `{ nombre, id_dashboard, id_canal, frecuencia: Diaria\|Semanal\|Mensual, hora: "HH:MM" (zona de la empresa), dias_semana: [0=lun…6=dom] (Diaria/Semanal), dia_mes: 1–31 (Mensual; el último día si el mes es más corto), activo }` |
| `PATCH` / `DELETE /envios/{id}` | Parcial; recalcula `proximo_envio`. |
| `POST /envios/{id}/enviar` | Lo envía ya, sin mover su próxima fecha. |
| `GET /reportes/dashboards/{id}/pdf` | Descarga el informe PDF del dashboard (con sesión y su alcance). |
| `GET /informes/{token}` | **Sin sesión**: el informe compartido. `404` si no existe o venció. |
| `POST /envios/ejecutar` | **Sin sesión**: para Cloud Scheduler, con la cabecera `X-Envios-Clave: ENVIOS_CLAVE`. Envía los que ya tocan → `{ revisados, enviados, fallidos }`. Sin `ENVIOS_CLAVE` configurada responde `404`. |

**Programador**: con `ENVIOS_PROGRAMADOR=true` (por defecto) la API revisa cada minuto. Cada envío se «reclama» moviendo su `proximo_envio` antes de mandarlo, así varias instancias no lo duplican. En Cloud Run (escala a cero) conviene `ENVIOS_PROGRAMADOR=false` y un job de Cloud Scheduler cada 5 minutos a `POST /api/v1/envios/ejecutar`.

### 6.15 Google Calendar: tiempo en reuniones (`/calendario`)

Cada persona conecta **su** Google Calendar (OAuth, solo lectura de eventos: `calendar.events.readonly`) y ve en Mi perfil sus horas en reuniones por mes y por semana. Solo lo ve ella; no afecta la capacidad ni los reportes. Requiere `GOOGLE_OAUTH_CLIENT_ID` y `GOOGLE_OAUTH_CLIENT_SECRET` (cliente «Aplicación web» con la redirección `{API_URL_PUBLICA o http://localhost:8000}/api/v1/calendario/oauth/callback`); sin ellos `disponible = false`. El refresh token se guarda cifrado (clave derivada de `SECRET_KEY`).

**Regla de reunión** (las «Estadísticas de tiempo» de Google no tienen API; se recalculan igual): evento con hora (no de todo el día), no cancelado, de tipo normal (no tiempo de concentración, fuera de la oficina ni ubicación de trabajo), con al menos otra persona invitada (las salas no cuentan) y no rechazado por ti. Las que se enciman cuentan una vez; las que cruzan de mes se recortan.

| Método y ruta | Descripción |
| :--- | :--- |
| `GET /calendario/estado` | `{ disponible, conectado, correo_google, fecha_conexion }` |
| `POST /calendario/conectar` | `{ url }` de Google para autorizar; al volver, la API redirige a `{APP_URL}/perfil?calendario=conectado\|cancelado\|sin_permiso\|error`. |
| `GET /calendario/reuniones?mes=AAAA-MM` | `{ mes, horas, reuniones, semanas: [{ inicio (lunes), horas }], correo_google, calculado }`. Por defecto, el mes actual. `422` si no hay conexión o el permiso fue revocado (entonces se borra la conexión). |
| `DELETE /calendario` | Revoca el permiso en Google y borra la conexión. |

### 6.16 Proveedores externos (`/proveedores` y `/proyectos/{id}/proveedores`)

Proveedores que participan en un proyecto con un **contrato de monto fijo** que se libera en **pagos**. Su gente no entra a la app: cada tarea del proveedor la actualiza un **supervisor interno**.

- **Catálogo** (`/proveedores`): lo administran Gerentes y Administrador; cualquiera lo consulta. Uno en uso no se elimina (`409`): se desactiva (`activo=false`) y deja de ofrecerse para contratos y recursos nuevos. Los recursos externos del Equipo pertenecen a un proveedor (`usuario.id_proveedor`).
- **Contrato**: uno por proveedor en cada proyecto **de primer nivel** (normal o conjunto); sus tareas pueden estar en cualquier parte de la familia. Desde un subproyecto, `GET` devuelve los del conjunto; crearlos ahí responde `422`. Los gestiona quien gestiona el proyecto **y** ve costos (Gerente o Administrador). Los montos solo los ven ellos (para los demás, `null`).
- **Tareas del proveedor**: `POST /proyectos/{id}/tareas` con `id_proveedor` (debe tener contrato) e `id_usuario` = supervisor interno. **No llevan horas** (`horas_asignadas` se guarda en 0 y no admiten `horas_reales`): no consumen capacidad, presupuesto ni costo por hora. `TareaRead` trae `id_proveedor` y `nombre_proveedor`.
- **Pagos**: su suma no excede el contrato. Con `id_hito` (un entregable de la familia del proyecto) se **liberan al aprobarse**; sin él (p. ej. un anticipo) están liberados desde el inicio. Estado calculado: `Pagado` (tiene `fecha_pago`) · `Liberado` · `Programado`. Solo se registra como pagado lo liberado; un pago registrado no cambia de monto ni de entregable (primero se deshace con `fecha_pago: null`). Un entregable que libera un pago no se puede eliminar, ni la tarea que lo contiene (`422`).
- **Costo** (`GET /proyectos/{id}/costo`): agrega `contratos [{ nombre_proveedor, monto_total, monto_pagado }]`, `monto_contratos`, `monto_contratos_pagado`, `monto_total_planeado` (horas internas + contratos) y `monto_total_ejercido` (horas ejercidas + pagos).

| Método y ruta | Descripción |
| :--- | :--- |
| `GET /proveedores?activo=` | `[{ id_proveedor, nombre, contacto_nombre, contacto_correo, contacto_telefono, notas, activo, contratos, contratos_abiertos, recursos_externos, monto_contratado, monto_pagado }]` (contratos de proyectos visibles). |
| `POST /proveedores` | `{ nombre, contacto_nombre?, contacto_correo?, contacto_telefono?, notas? }`. Nombre único sin distinguir mayúsculas (`409`). |
| `GET` / `PATCH` / `DELETE /proveedores/{id}` | `PATCH` parcial (incluye `activo`). `DELETE`: `409` si tiene contratos, tareas o recursos externos. |
| `GET /proveedores/{id}/contratos` | Sus contratos en los proyectos visibles (`ContratoRead` + `nombre_proyecto`, `estado_proyecto`). |
| `GET /proyectos/{id}/proveedores` | `ContratoRead[]`: proveedor y contacto, `numero_contrato`, `alcance`, vigencia, responsable, montos (`monto_total`, `monto_programado`, `monto_liberado`, `monto_pagado`, `monto_sin_programar`), `pagos` y `avance { tareas, finalizadas, vencidas, porcentaje, entregables_pendientes, entregables_atrasados, esperando: TareaRelacionada[] }` (`esperando`: tareas de otros sin terminar que dependen de una tarea del proveedor sin terminar). |
| `POST /proyectos/{id}/proveedores` | `{ id_proveedor, monto_total, numero_contrato?, alcance?, fecha_inicio?, fecha_fin?, id_responsable? }`. `409` si ya tiene contrato. |
| `PATCH` / `DELETE /proyectos/{id}/proveedores/{id_contrato}` | El proveedor no cambia. `monto_total` no baja de la suma de los pagos. `DELETE`: `409` si el proveedor tiene tareas en el proyecto o pagos registrados. |
| `POST /proyectos/{id}/proveedores/{id_contrato}/pagos` | `{ concepto, monto, id_hito?, fecha_programada? }` → `ContratoRead`. |
| `PATCH /proyectos/{id}/proveedores/{id_contrato}/pagos/{id_pago}` | Parcial; `{ fecha_pago, referencia }` registra el pago, `fecha_pago: null` lo deshace → `ContratoRead`. |
| `DELETE /proyectos/{id}/proveedores/{id_contrato}/pagos/{id_pago}` | Solo si no está pagado → `ContratoRead`. |

### 6.17 Control PMO: horas, finanzas, plan, riesgos, estatus, valor y portafolio

Todo se calcula al momento salvo los registros capturados. Montos solo para Gerente y Administrador; quien gestiona el proyecto edita (en un conjunto, cada riesgo o lección se edita con el `id_proyecto` donde vive).

**Semáforos.** `semaforo` (plazo): el peor entre el avance real contra el esperado (días hábiles, pesos por horas; ≥ 15 puntos Rojo, ≥ 5 Amarillo), y el fin actual (proyectado, nunca antes de hoy; o el cierre real) contra el **plan inicial** (`fecha_plan_inicial`; sin tareas, la fecha comprometida): > 10 días hábiles Rojo, > 0 Amarillo. Son los mismos días que `desfase_dias`, incluidos los aceptados con cambios aprobados. `semaforo_costo`: CPI < 0.85 o EAC > 110 % del presupuesto → Rojo; CPI < 0.95 o EAC > presupuesto → Amarillo; nulo sin costo real. `fecha_proyectada`: fin por ruta crítica. Los tres vienen en `ProyectoRead`.

**Desfase contra el plan inicial** (también en `ProyectoRead`, calculado al leer): `fecha_plan_inicial` es el fin de la última tarea en la primera versión del plan (línea base v1; un subproyecto usa las suyas dentro de la del conjunto). Sin línea base, `plan_fijado: false` y se usa la última tarea del plan actual (provisional). `fecha_fin_esperada` es el cierre real o, abierto, el fin proyectado (nunca antes de hoy). `desfase_dias` = días hábiles del plan inicial al fin actual (+ tarde, − ventaja), `desfase_comprometido_dias` = días hábiles de la fecha comprometida al fin actual (nulo sin comprometida) y `desfase_aprobado_dias` = días ya aceptados con cambios aprobados.

| Endpoint | Descripción |
|---|---|
| `GET /horas/semana?semana=&id_usuario=` | `SemanaHoras`: tareas de la persona en la semana con horas por día. La persona, su Gerente o el Administrador. |
| `GET /horas/resumen?desde=&hasta=&id_usuario=` | `ResumenHoras`: lo trabajado en el periodo (máx. 366 días): `total`, `capacidad` y `capacidad_a_hoy` (capacidad semanal prorrateada por la jornada del calendario, semana tipo lunes–sábado), `dias` [{ fecha, horas, jornada }] y `tareas` con horas en el periodo o finalizadas en él (`tipo` Proyecto/Recurrente/Soporte, `horas` del periodo, `finalizada_en_periodo`). Las de proyectos que quien consulta no ve solo cuentan en el total. Mismos permisos que `/horas/semana`. |
| `PUT /horas/semana` | `{ id_usuario?, celdas: [{ id_tarea, fecha, horas }] }`; `horas: 0` borra. Sin días futuros, sin tareas de proveedor, ≤ 24 h por día. `tarea.horas_reales` = suma de registros; capturar `horas_reales` al finalizar registra la diferencia (no puede ser menor a lo registrado). |
| `GET /tareas/{id}/horas` | Registros de la tarea. |
| `GET` / `PUT /proyectos/{id}/presupuesto` | Por partida (mano de obra, proveedores, otros): aprobado, planeado y ejercido. Se fija solo en el proyecto de primer nivel. |
| `GET` / `POST /proyectos/{id}/gastos`, `PATCH` / `DELETE …/{id_gasto}` | `{ concepto, categoria: Licencias|Infraestructura|Servicios|Otro, monto, fecha, pagado, nota? }`. |
| `GET /proyectos/{id}/valor-ganado` | `{ unidad: $|%, con_presupuesto, bac, pv, ev, ac, cv, sv, cpi, spi, eac, etc, vac, tcpi, avance_real, avance_esperado, curva: [{ fecha, pv, ev, ac }] }`. Sin permiso de montos, en % del BAC. |
| `GET /proyectos/{id}/flujo-caja` | Por mes: planeado y real de mano de obra, proveedores y gastos, y acumulados. |
| `GET /proyectos/{id}/pronostico` | `{ fecha_proyectada, fecha_comprometida, desfase_dias, ruta_critica, tareas }` con inicio/fin proyectados, holgura y atraso (días hábiles) por tarea abierta. |
| `GET /proyectos/{id}/historial-fechas` | `CambioFechaRead[]` más reciente primero: `campo` (`fecha_tentativa`/`fecha_comprometida`), `fecha_anterior` (nula en la inicial), `fecha_nueva`, `motivo`, `actor_nombre`, `fecha`, `id_solicitud_cambio` (si la movió un cambio aprobado; su descripción es el motivo) y `nombre_proyecto`. En un conjunto incluye sus subproyectos. Misma visibilidad que el proyecto. |
| `GET` / `POST /proyectos/{id}/lineas-base` | Versiones y el plan vigente; `POST { motivo, actualizar_tareas }` fija una (con `actualizar_tareas`, las fechas vigentes pasan a ser la línea base de las tareas abiertas). |
| `GET` / `POST /proyectos/{id}/cambios`, `PATCH` / `DELETE …/{id_cambio}` | `{ titulo, descripcion, justificacion?, tipo, impacto_dias, impacto_horas, impacto_monto, partida }`; solo se editan o borran propuestos. |
| `POST /proyectos/{id}/cambios/{id_cambio}/decision` | `{ aprobar, comentario? }`. Product Owner (o quien gestiona si es externo). Aprobado: mueve la fecha comprometida (días hábiles), las horas y la partida, y fija una línea base del proyecto (las tareas conservan la suya). |
| `GET` / `POST /proyectos/{id}/riesgos`, `PATCH` / `DELETE …/{id_riesgo}` | Probabilidad e impacto 1–5, `severidad`, `nivel`, estrategia, plan, responsable, revisión; `estado: Abierto|Cerrado` por `PATCH`. |
| `POST /proyectos/{id}/riesgos/{id_riesgo}/materializar` | `{ id_tarea?, causa_raiz, responsable_origen, descripcion? }` registra el bloqueo y liga el riesgo. |
| `GET` / `PUT /proyectos/{id}/estatus` | Reporte semanal `{ semana?, semaforo_lider, logros, proximos_pasos, decisiones_requeridas?, riesgos_problemas? }`; uno por semana con foto de avance, semáforos y fecha proyectada. |
| `GET` / `PUT /proyectos/{id}/business-case` | Beneficios anuales, costo de operación, inversión (o presupuesto / costo planeado), horizonte; `evaluacion { roi, payback_meses, relacion_beneficio_costo, … }`. |
| `GET` / `POST /proyectos/{id}/beneficios`, `DELETE …/{id_beneficio}` | Beneficio realizado por mes contra el estimado (`cumplimiento`). |
| `GET /proyectos/{id}/cierre`, `POST …/cierre/aceptacion` | Lista de cierre calculada; la aceptación exige todos los puntos y la registra el Product Owner (o quien gestiona si es externo). |
| `GET` / `POST /proyectos/{id}/lecciones`, `DELETE …/{id_leccion}` | `{ tipo: Acierto|Mejora, categoria, descripcion, recomendacion? }`. |
| `GET` / `POST /demanda`, `PATCH` / `DELETE /demanda/{id}` | Solicitudes con `puntaje` (35 % valor, 25 % urgencia, 20 % riesgo de no hacer, 20 % alineación). Cualquier persona registra; Gerente y Administrador ven todas, priorizan y reciben un aviso; un proyecto creado con `id_solicitud` la pasa a `En Ejecución`. `Rechazado` exige motivo en `notas_analisis` (`422`). `SolicitudRead` trae `id_encargado`; el encargado también la ve. |
| `POST /demanda/{id}/aprobar` | `{ id_encargado }` (persona activa, no un `Activo`). Gerente, Director o Administrador. Desde `Solicitado`/`En Análisis` (con departamentos) pasa a `Aprobada` **sin crear el proyecto**: avisa al solicitante (`Aprobada`) y al encargado (`Asignada`). Ya `Aprobada`, cambia al encargado. `422` en otro estado. |
| `GET /portafolio/capacidad?meses=6` | Por departamento y mes: capacidad planificable, horas comprometidas en tareas abiertas y demanda en cartera. Gerente y Administrador. |


### 6.18 Bitácora y notas del proyecto (`/proyectos/{id}/bitacora`, `/proyectos/{id}/notas`)

La bitácora es de **solo inserción**: un disparador en la BD rechaza borrar o reescribir entradas (0039). Cada entrada
lleva `id_proyecto`, así que el historial del proyecto incluye sus tareas, entregables, asignaciones y notas; en un
conjunto, también las de sus subproyectos. Se conserva aunque el proyecto o la tarea se eliminen.

| Endpoint | Descripción |
|---|---|
| `GET /proyectos/{id}/bitacora` | `Paginado<BitacoraProyectoRead>`, lo más reciente primero. Filtros: `entidad` (`proyecto`, `tarea`, `hito`, `asignacion`, `nota`), `id_actor`, `desde`/`hasta` (fechas locales, inclusivas), `buscar` (texto del resumen), `limit`, `offset`. Quien ve el proyecto. |
| `GET /proyectos/{id}/bitacora/exportar` | Lo mismo en CSV (UTF-8 con BOM, para Excel). |
| `GET /proyectos/{id}/notas` | Notas de la PMO: fijadas primero, luego las más recientes. |
| `POST /proyectos/{id}/notas` | `{texto, fijada?}`. Quien ve el proyecto (también cerrado); fijar al crear, quien lo gestiona. |
| `PATCH /proyectos/{id}/notas/{id_nota}` | `{texto?, fijada?}`. Texto: solo el autor. Fijar/desfijar: el autor o quien gestiona el proyecto. |
| `DELETE /proyectos/{id}/notas/{id_nota}` | El autor o quien gestiona el proyecto. El texto queda en la bitácora. |
