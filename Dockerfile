# Alpine: sin las herramientas de Debian (util-linux, perl, systemd…) que acumulaban vulnerabilidades sin corrección.
FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /code

# Parches de seguridad del sistema publicados después de la imagen base (openssl, zlib…).
RUN apk upgrade --no-cache

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY docker-entrypoint.sh .
RUN chmod +x docker-entrypoint.sh

RUN adduser -D appuser
USER appuser

# El entrypoint aplica las migraciones pendientes al arrancar (MIGRAR_AL_ARRANCAR=false lo desactiva).
# Cloud Run inyecta PORT; en local usa 8000.
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
