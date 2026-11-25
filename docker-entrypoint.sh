#!/bin/sh
# Aplica las migraciones pendientes antes de levantar la API (Cloud Run, docker compose o manual).
# MIGRAR_AL_ARRANCAR=false lo desactiva, p. ej. para correr una migración larga a mano.
set -e

if [ "${MIGRAR_AL_ARRANCAR:-true}" = "true" ]; then
  alembic upgrade head
fi

exec "$@"
