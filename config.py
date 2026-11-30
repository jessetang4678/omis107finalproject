import os

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Load variables from .env (local development). Real environment variables,
# such as those set on Cloud Run, take precedence.
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _database_url():
    # Locally, DEV_DATABASE_URL (from .env) wins. On Cloud Run .env is not
    # uploaded, so only DATABASE_URL is set and the production database is used.
    url = os.environ.get("DEV_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        return "sqlite:///" + os.path.join(BASE_DIR, "instance", "marketplace.db")
    # Neon hands out postgresql:// URLs; tell SQLAlchemy to use psycopg (v3).
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Config:
    # Set SECRET_KEY in the environment for anything beyond local development.
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Neon closes idle connections; check each one before use.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # AI search. The API key is read from ANTHROPIC_API_KEY by the anthropic library.
    AI_MODEL = "claude-opus-5-5"
    AI_SEARCHES_PER_HOUR = 10
    AI_SEARCH_MAX_CANDIDATES = 100


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
