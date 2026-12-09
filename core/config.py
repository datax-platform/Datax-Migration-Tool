"""Configuraciones y conexiones de la plataforma DataX Migration Studio."""

import os
from sqlalchemy import create_engine

# Único archivo de configuración: el .env de la raíz del proyecto.
# (Docker también lo usa vía env_file en docker-compose.)
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT_DIR, ".env")

try:
    from dotenv import dotenv_values
    # Una variable que ya existe con valor (p. ej. inyectada por Docker) se respeta;
    # una que no existe o llega vacía se toma del .env.
    for _k, _v in dotenv_values(ENV_PATH).items():
        if _v is not None and not os.environ.get(_k):
            os.environ[_k] = _v
except ImportError:
    pass

DEFAULT_OLD_REPO = os.getenv("OLD_REPO_PATH", r"tu ruta")
DEFAULT_NEW_REPO = os.getenv("NEW_REPO_PATH", r"tu ruta")

# Fallback automático a volúmenes montados dentro de Docker
if not os.path.exists(DEFAULT_OLD_REPO) and os.path.exists("/repos/old"):
    DEFAULT_OLD_REPO = "/repos/old"
if not os.path.exists(DEFAULT_NEW_REPO) and os.path.exists("/repos/new"):
    DEFAULT_NEW_REPO = "/repos/new"
# Fallbacks genéricos para credenciales y host
_GENERIC_HOST = os.getenv("HOST", "10.0.0.16")
_GENERIC_USER = os.getenv("USER", "")
_GENERIC_PASS = os.getenv("PASSWORD", "")

# Base de datos
DEFAULT_DB_HOST = os.getenv("DB_HOST", _GENERIC_HOST)
DEFAULT_DB_PORT = int(os.getenv("DB_PORT", 5434))
DEFAULT_DB_USER = os.getenv("DB_USER", _GENERIC_USER or "postgres")
DEFAULT_DB_PASS = os.getenv("DB_PASS", _GENERIC_PASS or "datax")
DEFAULT_DB_NAME = os.getenv("DB_NAME", "platform_db")

# Servidor Remoto (SSH / Despliegue / Airflow)
DEFAULT_SSH_HOST = os.getenv("SSH_HOST", _GENERIC_HOST)
DEFAULT_SSH_PORT = int(os.getenv("SSH_PORT", os.getenv("PORT", 22)))
DEFAULT_SSH_USER = os.getenv("SSH_USER", os.getenv("SSH_USERNAME", _GENERIC_USER or "datax-pds"))
DEFAULT_SSH_PASS = os.getenv("SSH_PASS", os.getenv("SSH_PASSWORD", _GENERIC_PASS or ""))

DEFAULT_GITHUB_REPO = os.getenv("GITHUB_REPO", "datax-platform/data-processing-modules")
DEFAULT_GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")

DEFAULT_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Taiga Kanban
DEFAULT_TAIGA_HOST = os.getenv("TAIGA_HOST", "https://investigaciontaiga.datax.com.bo")
DEFAULT_TAIGA_USER = os.getenv("TAIGA_USER", "")
DEFAULT_TAIGA_PASS = os.getenv("TAIGA_PASS", "")
DEFAULT_TAIGA_PROJECT_SLUG = os.getenv("TAIGA_PROJECT_SLUG", "procesamiento-de-archivos-2")

def get_engine(host=DEFAULT_DB_HOST, port=DEFAULT_DB_PORT, user=DEFAULT_DB_USER, password=DEFAULT_DB_PASS, database=DEFAULT_DB_NAME):
    return create_engine(f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}")
