from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "Petroil Project Manager API"
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = False

    POSTGRES_USER: str = "petroil"
    POSTGRES_PASSWORD: str = "petroil"
    POSTGRES_DB: str = "petroil"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    DATABASE_URL: str | None = None

    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    # Zona horaria de la empresa: define dónde empieza y termina cada día al medir bloqueos en días hábiles.
    ZONA_HORARIA: str = "America/Mexico_City"

    # Autenticación: login corporativo con Auth0 de Petroil. Desactivada, toda petición actúa como un
    # Administrador local: útil solo en desarrollo.
    AUTH_ENABLED: bool = False
    # Firma el token de solo lectura del asistente (HS256). Obligatoria con AUTH_ENABLED: genera una con
    # `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
    SECRET_KEY: str = ""
    # Login corporativo (Auth0 de Petroil): tenant y API (audience) para los que se emiten los tokens.
    AUTH0_DOMAIN: str = ""
    AUTH0_AUDIENCE: str = ""
    # Ligar en el primer acceso también por número de empleado. Solo si la conexión de empleados es la única
    # habilitada en la aplicación de Auth0 y no permite registrarse (si no, cualquiera elegiría el número de otro).
    AUTH0_LIGAR_POR_NUMERO: bool = False
    # Vida del token que la app entrega al asistente de IA (solo lectura, en nombre de la persona).
    ASISTENTE_TOKEN_MINUTOS: int = 15
    # Servidor del agente (project-manager-agent). Vacío: el asistente no está disponible en la app.
    ASISTENTE_URL: str = ""
    ASISTENTE_CLAVE: str = ""
    # En Cloud Run el agente es privado: la API se identifica con su cuenta de servicio (ID token de Google).
    ASISTENTE_IAM: bool = False
    # Preguntas por persona en una ventana de 10 minutos (freno ante abuso y costo).
    ASISTENTE_MAX_PREGUNTAS: int = 30
    # Envíos de reportes a Google Chat. APP_URL: dirección de la app para el botón «Abrir en la app» de los mensajes.
    APP_URL: str = ""
    # Revisa cada minuto, dentro de la API, los envíos programados que tocan. En Cloud Run (escala a cero) se apaga
    # y Cloud Scheduler llama a `POST /api/v1/envios/ejecutar` con la cabecera `X-Envios-Clave: ENVIOS_CLAVE`.
    ENVIOS_PROGRAMADOR: bool = True
    ENVIOS_CLAVE: str = ""
    # Los informes PDF se comparten por un enlace propio de la API (Google Chat no acepta adjuntos por webhook).
    # API_URL_PUBLICA: dirección pública de la API para esos enlaces; vacía, http://localhost:8000.
    API_URL_PUBLICA: str = ""
    INFORMES_DIAS: int = 30
    # Google Calendar (tiempo en reuniones en Mi perfil): cliente OAuth «Aplicación web» del proyecto de GCP. Sin él,
    # la opción no aparece. Redirección autorizada: {API_URL_PUBLICA o http://localhost:8000}/api/v1/calendario/oauth/callback
    GOOGLE_OAUTH_CLIENT_ID: str = ""
    GOOGLE_OAUTH_CLIENT_SECRET: str = ""
    # Documentos de proyectos y tareas en Cloud Storage. Sin bucket, la sección de documentos no aparece. Ubicación y
    # proyecto de GCP de cada ambiente: `python -m app.cli.documentos_bucket` crea o ajusta el bucket con estos valores.
    DOCUMENTOS_BUCKET: str = ""
    DOCUMENTOS_PROYECTO_GCP: str = ""
    DOCUMENTOS_REGION: str = "us-central1"
    DOCUMENTOS_MAX_MB: int = 50
    # Cómo viajan los archivos (ver almacenamiento): `firmado`, directo al bucket con URLs firmadas (GKE con Workload
    # Identity); `api`, a través de esta API con las credenciales de la persona (local, sin cuentas de servicio).
    # `auto` elige según las credenciales de Google.
    DOCUMENTOS_MODO: Literal["auto", "firmado", "api"] = "auto"
    # IA asistida en formularios (p. ej. mejorar la redacción de una solicitud): Gemini en Vertex AI con las
    # credenciales de Google (las de gcloud en local; la cuenta de servicio en GCP, con roles/aiplatform.user). Sin
    # proyecto, los botones de IA no aparecen. IA_MODELO es el mismo que `MODELO` del agente.
    IA_PROYECTO_GCP: str = ""
    IA_REGION: str = "us-central1"
    IA_MODELO: str = "gemini-2.5-flash"
    # Plantilla de Model Armor (projects/…/locations/…/templates/…); vacía, el texto no se filtra (solo en desarrollo).
    IA_MODEL_ARMOR_TEMPLATE: str = ""
    # Peticiones por persona en una ventana de 10 minutos (freno ante abuso y costo).
    IA_MAX_PETICIONES: int = 20
    # Solo en modo firmado, si las credenciales no son de una cuenta de servicio: la cuenta que firma (vía IAM).
    DOCUMENTOS_FIRMA_SA: str = ""
    # Solo con AUTH_ENABLED=false: id de la persona del Equipo con la que actúa la sesión local
    # con el rol de acceso de esa persona (cambiándolo se prueba cada perfil). Vacío: "Administrador local", sin persona.
    LOCAL_ID_USUARIO: int | None = None

    @field_validator("LOCAL_ID_USUARIO", mode="before")
    @classmethod
    def _vacio_es_none(cls, v):
        return None if v in ("", None) else v

    @field_validator("SECRET_KEY")
    @classmethod
    def _clave_segura(cls, v: str, info):
        if info.data.get("AUTH_ENABLED") and len(v) < 32:
            raise ValueError("Con AUTH_ENABLED=true define SECRET_KEY (al menos 32 caracteres aleatorios)")
        return v

    @field_validator("AUTH0_AUDIENCE")
    @classmethod
    def _auth0_completo(cls, v: str, info):
        if info.data.get("AUTH_ENABLED") and not (v and info.data.get("AUTH0_DOMAIN")):
            raise ValueError("Con AUTH_ENABLED=true define AUTH0_DOMAIN y AUTH0_AUDIENCE")
        return v

    @property
    def database_url(self) -> str:
        if self.DATABASE_URL:
            return self.DATABASE_URL
        if self.POSTGRES_HOST.startswith("/"):
            # Socket Unix (Cloud SQL en Cloud Run: /cloudsql/PROYECTO:REGION:INSTANCIA)
            url = URL.create(
                "postgresql+asyncpg",
                username=self.POSTGRES_USER,
                password=self.POSTGRES_PASSWORD,
                database=self.POSTGRES_DB,
                query={"host": self.POSTGRES_HOST},
            )
        else:
            url = URL.create(
                "postgresql+asyncpg",
                username=self.POSTGRES_USER,
                password=self.POSTGRES_PASSWORD,
                host=self.POSTGRES_HOST,
                port=self.POSTGRES_PORT,
                database=self.POSTGRES_DB,
            )
        return url.render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
