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


DEV_SECRET_KEY = "dev-only-change-me"

# Cloud Run sets K_SERVICE on every instance, so this is True only in production.
ON_CLOUD_RUN = bool(os.environ.get("K_SERVICE"))


class Config:
    # The fallback is for local development only. create_app refuses to start
    # on Cloud Run without a real key, since anyone who knows the key can forge
    # a session cookie and log in as any user.
    SECRET_KEY = os.environ.get("SECRET_KEY") or DEV_SECRET_KEY

    # Session cookie: never readable by JavaScript, not sent on cross-site
    # form posts, and only sent over HTTPS in production (local dev is http).
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = ON_CLOUD_RUN

    # Login lockout: this many failed passwords for one username within the
    # window blocks further tries for that username until the window passes.
    LOGIN_MAX_FAILURES = 5
    LOGIN_LOCKOUT_MINUTES = 15

    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Neon closes idle connections; check each one before use.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # Listing photos go to this private Google Cloud Storage bucket. Locally,
    # leave it unset to keep photos in instance/photos instead.
    GCS_BUCKET = os.environ.get("GCS_BUCKET")
    MAX_LISTING_PHOTOS = 5
    MAX_REPORT_PHOTOS = 3

    # AI search. The API key is read from ANTHROPIC_API_KEY by the anthropic library.
    AI_MODEL = "claude-opus-5-5"
    AI_SEARCHES_PER_HOUR = 10
    AI_SEARCH_MAX_CANDIDATES = 100


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret-key"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
