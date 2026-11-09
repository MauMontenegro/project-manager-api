"""Crea o ajusta el bucket de documentos con las variables DOCUMENTOS_* del ambiente.

    python -m app.cli.documentos_bucket            # muestra lo que haría
    python -m app.cli.documentos_bucket --aplicar  # lo crea o lo ajusta

- Bucket DOCUMENTOS_BUCKET en el proyecto DOCUMENTOS_PROYECTO_GCP y la región DOCUMENTOS_REGION (la región no se
  puede cambiar después de crearlo: si no coincide, se avisa y no se toca).
- Privado: acceso uniforme y prevención de acceso público. Solo se entra con URLs firmadas por la API.
- Borrado suave de 30 días: lo eliminado se puede recuperar.
- CORS para CORS_ORIGINS y APP_URL (el navegador sube y descarga directo del bucket).

Quien lo ejecute necesita roles/storage.admin en el proyecto. La API, después, solo necesita
roles/storage.objectAdmin sobre este bucket.
"""
import sys

from google.api_core.exceptions import NotFound

from app.core.config import settings
from app.services.almacenamiento import _cliente

RETENCION_SEGUNDOS = 30 * 24 * 3600


def _origenes() -> list[str]:
    return sorted({o.rstrip("/") for o in [*settings.CORS_ORIGINS, settings.APP_URL] if o})


def main(aplicar: bool) -> None:
    if not settings.DOCUMENTOS_BUCKET:
        sys.exit("Define DOCUMENTOS_BUCKET (y DOCUMENTOS_PROYECTO_GCP, DOCUMENTOS_REGION)")
    cliente = _cliente()[0]
    region = settings.DOCUMENTOS_REGION.upper()
    cors = [{
        "origin": _origenes(), "method": ["PUT", "GET", "HEAD"],
        "responseHeader": ["Content-Type", "Content-Disposition", "x-goog-content-length-range"], "maxAgeSeconds": 3600,
    }]
    print(f"Bucket gs://{settings.DOCUMENTOS_BUCKET} · proyecto {cliente.project} · región {region}")
    print(f"CORS: {', '.join(cors[0]['origin'])}")
    try:
        bucket = cliente.get_bucket(settings.DOCUMENTOS_BUCKET)
        if bucket.location != region:
            sys.exit(f"El bucket ya existe en {bucket.location}, no en {region}: usa otro nombre o ajusta DOCUMENTOS_REGION")
        print("Ya existe: se ajustan acceso, borrado suave y CORS.")
    except NotFound:
        bucket = cliente.bucket(settings.DOCUMENTOS_BUCKET)
        print("No existe: se creará.")
    if not aplicar:
        print("Nada cambió. Ejecuta con --aplicar.")
        return

    bucket.iam_configuration.uniform_bucket_level_access_enabled = True
    bucket.iam_configuration.public_access_prevention = "enforced"
    bucket.soft_delete_policy.retention_duration_seconds = RETENCION_SEGUNDOS
    bucket.cors = cors
    if bucket.time_created is None:
        cliente.create_bucket(bucket, location=region)
    else:
        bucket.patch()
    print("Listo.")


if __name__ == "__main__":
    main("--aplicar" in sys.argv[1:])
