# Login con Auth0 de Petroil

Fecha: 2026-11-25 · Rama: `feature/auth0` (API y app)

## Para qué

Que la gente de la DTI entre al PMO con la misma cuenta corporativa de Petroil que usa en otros sistemas (Auth0),
en lugar de una contraseña propia del PMO. Se sigue el patrón de ControlVehicular (`vehicular-admin` + `control-vehicular`).

## Decisiones del usuario

- Se usa Auth0 de Petroil (tenant `petroil-dev.auth0.com`).
- Se entra con correo **o** con número de empleado (lo resuelve la pantalla de Auth0, no el PMO).
- Solo entra personal de la DTI registrado en Equipo; los usuarios son distintos a los de ControlVehicular.
- **Se quita el login con contraseña** (por ahora, sin respaldo para el Administrador).
- Para probar, se reutiliza la aplicación de Auth0 de ControlVehicular en local; la aplicación propia del PMO se
  crea antes de subir a testing (solo cambian variables de entorno).

## Objetivos

- Botón «Entrar con tu cuenta de Petroil» → pantalla de Auth0 → de vuelta al PMO con sesión.
- La API acepta solo tokens de Auth0 válidos y reconoce a la persona de Equipo que corresponde.
- Quien inicia sesión en Auth0 pero no está en Equipo (o está inactivo) ve «No tienes acceso a este sistema».
- Roles, visibilidad por rol, «Ver como» y el asistente siguen funcionando igual.

## No objetivos

- Alta automática de personas al entrar (la persona debe existir en Equipo).
- Permisos o roles desde Auth0: el rol sigue viviendo en Equipo.
- Crear la aplicación/API propia en Auth0 ni la Action de número de empleado (lo hace quien administre Auth0).
- Botón para desligar una cuenta de Auth0 (si hiciera falta, se limpia `id_auth0` en la base).

## Antiobjetivos

- Que alguien entre como otra persona por coincidencias débiles (p. ej. ligar por nombre).
- Que un usuario de ControlVehicular que no es de la DTI vea cualquier dato del PMO.
- Que el login deje a alguien girando sin fin en el móvil (lección de ControlVehicular: usar tokens de refresco).

## Enfoques considerados

1. **Verificar el token de Auth0 en cada petición (elegido).** El front obtiene el access token con el SDK de Auth0
   y lo manda como `Bearer`; la API valida firma RS256 contra el JWKS del tenant (en caché), `iss`, `aud` y `exp`.
   Sin estado en el servidor, sin Redis, y el SDK renueva el token solo.
2. Sesión en Redis como ControlVehicular (`POST /auth/session` + `X-Session-ID`). Más piezas (Redis no existe en
   este proyecto) para el mismo resultado.
3. Canjear el token de Auth0 por la sesión propia actual (HS256) al entrar. Reutiliza más código, pero mantiene dos
   sistemas de sesión y la sesión no se entera si Auth0 desactiva a la persona.

Elegido el 1 (decisión de Claude, el usuario delegó el cómo): menos piezas y es el uso estándar de Auth0.

## Diseño

### Datos (migración 0050)

- `usuario.id_auth0` (texto, único, nulo): el `sub` de Auth0 una vez ligado. No se expone en respuestas ni se edita
  desde la app.
- `usuario.numero_empleado` (texto, único, nulo): editable en la ficha de la persona (Admin/quien gestiona equipo).
- Las columnas de contraseña (`password_hash`, `password_temporal`, `password_actualizada`) **se conservan** en la
  base sin uso, para poder volver atrás sin perder datos.

### API

- Config: `AUTH0_DOMAIN`, `AUTH0_AUDIENCE` (y se retiran `SESION_HORAS` y el uso de `SECRET_KEY` para personas;
  `SECRET_KEY` sigue firmando el token del asistente).
- `get_actor` con `AUTH_ENABLED=true`:
  - Token del asistente (HS256, `scope=asistente:lectura`): igual que hoy, sin la versión de contraseña.
  - Cualquier otro: se valida como token de Auth0 (PyJWT `PyJWKClient`, RS256, issuer `https://<dominio>/`,
    audience). Se busca la persona por `id_auth0`.
  - Si no hay nadie con ese `id_auth0`: **primer acceso**. Se piden los datos a `https://<dominio>/userinfo` con el
    mismo token (correo, nombre, nickname/username) y se busca en Equipo, en este orden: correo igual (sin
    mayúsculas) → número de empleado igual al identificador recibido (quitando el prefijo `100` si lo trae). Si hay
    exactamente una persona activa y sin `id_auth0`, se liga y se registra en la bitácora. Si no, `403` con código
    `sin_acceso` y el identificador recibido (para que el Admin sepa qué capturar).
- Se eliminan: `POST /auth/login`, `POST /auth/password`, restablecer contraseña de una persona, la CLI
  `app.cli.password`, `auth_service` de contraseñas y `app/core/passwords.py`.
- Primer Administrador en una base vacía: CLI nueva `python -m app.cli.alta_admin correo "Nombre"` (alta como
  Administrador de Dirección; se liga en su primer acceso).
- `AUTH_ENABLED=false` (desarrollo sin login) sigue igual.

### App

- Dependencia `@auth0/auth0-react`. Variables: `VITE_AUTH0_DOMAIN`, `VITE_AUTH0_CLIENT_ID`, `VITE_AUTH0_AUDIENCE`.
  Callback: `<origen>/auth/callback`.
- Opciones como ControlVehicular: `useRefreshTokens`, `useRefreshTokensFallback`, `cacheLocation: 'localstorage'`,
  scope `openid profile email offline_access`.
- `AuthProvider` toma el token con `getAccessTokenSilently` para `http.ts`; 401 → vuelve a la pantalla de entrada.
- Pantallas: Login (un botón, misma línea visual actual), `/auth/callback` (cargando) y «Sin acceso» (muestra el
  correo/número con el que entró y botón «Salir»).
- Se eliminan: formulario de contraseña, cambiar contraseña, restablecer/dar acceso en la ficha y `sesionLocal`
  (salvo lo de «Ver como»).
- Ficha de la persona: campo «Número de empleado».
- Local con la app de ControlVehicular: el front corre en `http://localhost:3000` (puerto configurable) porque es la
  URL registrada en esa aplicación de Auth0.

## Riesgos y cómo se verifican

- **Qué trae `userinfo` en la conexión de empleados** (ControlVehicular documenta que `email` a veces es el número de
  empleado). Se verifica en el primer login real; la búsqueda por número cubre ese caso.
- **CORS del front en local:** la app de Auth0 de ControlVehicular debe tener `http://localhost:3000` en Allowed Web
  Origins (ControlVehicular corre ahí en local, así que debería).
- **Token de ControlVehicular válido en el PMO y al revés:** aceptable mientras se comparta la app de Auth0; cada
  sistema exige que la persona esté registrada en su base.

## Pendiente para quien construye

- Nombres exactos de archivos, mensajes y pruebas.
- Caché del `id_auth0` → persona dentro de una petición (no hace falta entre peticiones).
