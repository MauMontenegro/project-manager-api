import os

# Las pruebas no dependen del .env de cada quien: con AUTH_ENABLED=true la configuración exige estos valores.
os.environ.setdefault("AUTH0_DOMAIN", "petroil-dev.auth0.com")
os.environ.setdefault("AUTH0_AUDIENCE", "https://api.petroil.dev/v1/project-manager")
os.environ.setdefault("SECRET_KEY", "x" * 48)
