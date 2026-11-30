# Estatus del proyecto: Sin atender · En curso · En Revisión · Pausado · Cancelado · Finalizado

Aprobado por el usuario el 2026-11-30 (opción A: renombrar los valores guardados).

## Decisiones del usuario
- «Sin Iniciar» → **Sin atender**; «Activo» → **En curso** (propuesta aceptada en lugar de «Atendiendo»);
  «Completado» → **Finalizado**. «En Revisión», «Pausado» y «Cancelado» se conservan.
- Se renombran los valores guardados (no solo etiquetas): API, reportes, exportaciones y asistente usan los nuevos.

## Diseño
- `EstadoProyecto` (= `EstadoEtapa`): miembros `SIN_ATENDER`, `EN_CURSO`, `EN_REVISION`, `PAUSADO`, `CANCELADO`,
  `FINALIZADO`. Las etapas cambian igual.
- Migración 0053: reemplaza valores en `proyecto.estado_proyecto`, `etapa_proyecto.estado_etapa`,
  `etapa_proyecto.estados_permitidos` y `plantilla_etapa.estados_permitidos`; recrea los CHECK. Downgrade inverso.
- La bitácora pasada no se reescribe.
- `TipoRecurso.ACTIVO` («Activo» como equipo físico) no se toca.
- «Iniciar proyecto» sigue igual: pasa de Sin atender a En curso.

## Plan (ejecución directa)
1. API: enum, migración, textos y mensajes; prueba de que se crea «Sin atender», se inicia «En curso» y se cierra
   «Finalizado»; suite verde.
2. App: tipos, colores, etiquetas y filtros; typecheck y build.
3. Agente: descripciones de herramientas e instrucciones.
4. Memoria, API.md y reconstruir la API local.
