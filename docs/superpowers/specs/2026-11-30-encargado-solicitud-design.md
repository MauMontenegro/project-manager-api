# Encargado de la solicitud: aprobar no crea el proyecto

Aprobado por el usuario el 2026-11-30.

## Intención

Hoy, al aprobar una solicitud, quien evalúa (Gerente, Director o Administrador) llena el alta completa del proyecto y
el proyecto nace en ese momento. El usuario quiere separar la decisión del armado: Dirección decide **si** se hace y
nombra a una **persona encargada**; esa persona recibe un aviso y arma el proyecto (plantilla, fechas, PO, etiquetas
y, en un conjunto, los líderes de cada departamento).

## Metas

- En el análisis de la solicitud, un selector **Encargado del proyecto**, obligatorio para aprobar.
- Aprobar ya no crea el proyecto: la solicitud pasa a un estado nuevo, **Aprobada** (en pantalla «Por armar»).
- El encargado recibe un aviso en la campana («Te asignaron el proyecto «…»») que lleva a la solicitud.
- El encargado (aunque sea rol Usuario) arma el proyecto desde la solicitud con el alta que ya existe; él queda fijo
  como líder (coordinador, si es conjunto) y elige a los líderes de cada subproyecto.
- Gerentes, Director y Administrador también pueden armarlo (siguen creando proyectos, como hoy); el líder sigue
  siendo el encargado.
- Mientras está por armar, los evaluadores pueden cambiar al encargado; el nuevo recibe aviso.

## No metas

- No cambia quién evalúa: siguen siendo Gerentes, Director y Administrador («por dirección» = los evaluadores de hoy).
- No cambia el formulario de alta del proyecto más allá de fijar al líder y su título.
- Sin correo: solo la campana.

## Enfoques

1. **Estado intermedio y el encargado arma el proyecto con el alta existente** (elegido). El proyecto nace completo,
   reutiliza `ProyectoFormModal` y `crear_proyecto`.
2. Crear al aprobar un proyecto vacío que el encargado completa. Descartado: contradice «no pase inmediatamente a
   crear el proyecto» y deja subproyectos sin líder en cartera y reportes.

## Diseño

**Datos (migración 0051).** `solicitud_demanda.id_encargado` (FK a `usuario`, nulo, `ON DELETE SET NULL`).
`EstadoDemanda.APROBADA = "Aprobada"` entre `En Análisis` y `En Ejecución`. `TipoAvisoSolicitud.ASIGNADA = "Asignada"`
(aviso al encargado). Se amplían los CHECK de ambos.

**API.**
- `POST /demanda/{id}/aprobar` con `{id_encargado}`: solo evaluadores; desde `Solicitado`/`En Análisis` aprueba
  (exige departamentos), cierra los avisos `Evaluar`, avisa al solicitante (`Aprobada`) y al encargado (`Asignada`).
  Desde `Aprobada` solo cambia al encargado y avisa al nuevo (el aviso del anterior queda leído).
  El encargado debe ser una persona activa (no un recurso de tipo `Activo`), igual que los líderes.
- `crear_proyecto`: exige solicitud en `Aprobada` y que quien crea sea su encargado o un evaluador (Gerente, Director o
  Administrador); `lider_id`
  debe ser el encargado. Al crear pasa a `En Ejecución` (como hoy) y cierra el aviso `Asignada`.
- La IA de definición (`/ia/definir-proyecto`) usa el mismo permiso.
- El encargado ve la solicitud (lista y detalle) aunque no sea evaluador ni solicitante.
- Una rechazable sigue siéndolo hasta armarse: rechazar desde `Aprobada` cierra el aviso del encargado.
- Si se borra el proyecto, la solicitud vuelve a `Aprobada` (con su encargado) en lugar de `En Análisis`.
- `dias_espera` solo cuenta en `Solicitado`/`En Análisis`.

**App.**
- `SolicitudModal` (análisis): sección Decisión con el selector de encargado; «Guardar y aprobar…» → «Aprobar»
  (guarda el análisis y llama a aprobar). En `Aprobada`: muestra al encargado y permite cambiarlo.
- Encargado: abre la solicitud en solo lectura con el botón **Armar proyecto**, que abre `ProyectoFormModal` con
  el líder fijo y título «Armar proyecto».
- `/solicitudes`: estado «Por armar»; acción «Armar proyecto» en la fila para el encargado y los evaluadores; los
  evaluadores ven «Por armar» entre sus pendientes. Portafolio deja de abrir el alta al aprobar.
- Campana: aviso `Asignada`; el de `Aprobada` deja de decir «ya es un proyecto».
- Solicitante: fase «Aprobada» explica que su encargado está armando el proyecto.

## Decisiones del builder (mías, corregibles)

- Rechazar desde «Por armar» se permite; reabrir sigue igual.
- Borrar el proyecto regresa la solicitud a «Por armar», no a análisis.
- Corrección del usuario (2026-11-30): los Gerentes siguen pudiendo crear (armar) proyectos.
