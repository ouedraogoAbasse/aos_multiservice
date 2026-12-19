"""Réglages Django — tout ce qui est secret ou propre à l'environnement vient de variables d'environnement."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent          # .../backend
PROJECT_ROOT = BASE_DIR.parent                              # racine du projet
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BASE_DIR / ".env")


def env(name, default=""):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


DEBUG = env_bool("DEBUG", False)
SECRET_KEY = env("SECRET_KEY", "dev-secret-change-me" if DEBUG else "")
if not SECRET_KEY:
    if env("RENDER"):
        raise RuntimeError("SECRET_KEY doit être défini en production.")
    SECRET_KEY = "dev-secret-change-me"

# ---- Hôtes / CSRF -----------------------------------------------------------
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1,.onrender.com").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
if env("RENDER_EXTERNAL_URL"):
    CSRF_TRUSTED_ORIGINS.append(env("RENDER_EXTERNAL_URL"))
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")   # derrière le proxy de Render
USE_X_FORWARDED_HOST = True

# ---- Applications -----------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "shop",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
}]
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

# ---- Base de données : SQLite dans le projet (aucun serveur à louer) ----------
DATA_DIR = Path(env("DATA_DIR") or (PROJECT_ROOT / "data")).resolve()
UPLOADS_DIR = DATA_DIR / "uploads"
LOGS_DIR = DATA_DIR / "logs"
for _d in (DATA_DIR, UPLOADS_DIR, LOGS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "aos.db",
        "OPTIONS": {
            "timeout": 20,
            "transaction_mode": "IMMEDIATE",
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
        },
    }
}

# ---- Sessions : deux espaces indépendants (client = user_id, vendeur/admin = admin_id)
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "aos_session"
SESSION_COOKIE_AGE = 7 * 24 * 3600
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = env_bool("COOKIE_SECURE", False)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_COOKIE_HTTPONLY = False     # le front React lit le cookie et renvoie X-CSRFToken
CSRF_COOKIE_SAMESITE = "Lax"

# ---- Internationalisation -------------------------------------------------------
LANGUAGE_CODE = "fr"
TIME_ZONE = "UTC"
USE_TZ = False                   # dates stockées en UTC naïf ("YYYY-MM-DD HH:MM:SS"), comme l'API d'origine
USE_I18N = False

# ---- Fichiers statiques : le front React compilé (client/dist) -----------------
CLIENT_DIST = Path(env("CLIENT_DIST") or (PROJECT_ROOT / "client" / "dist"))
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
if CLIENT_DIST.exists():
    WHITENOISE_ROOT = CLIENT_DIST
WHITENOISE_INDEX_FILE = True

# ---- E-mails ---------------------------------------------------------------------
EMAIL_HOST = env("SMTP_HOST", "smtp.gmail.com")
EMAIL_PORT = int(env("SMTP_PORT", "587"))
EMAIL_HOST_USER = env("SMTP_USER")
EMAIL_HOST_PASSWORD = env("SMTP_PASS")
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 15
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST_USER else "django.core.mail.backends.console.EmailBackend"
)
EMAIL_FROM_NAME = env("EMAIL_FROM_NAME", "AOS Multi-Service International")
DEFAULT_FROM_EMAIL = f"{EMAIL_FROM_NAME} <{EMAIL_HOST_USER or 'no-reply@localhost'}>"

# ---- Faso Arzeka (paiement) — identifiants UNIQUEMENT via variables d'environnement
SITE_URL = (env("SITE_URL") or env("RENDER_EXTERNAL_URL") or "http://localhost:5173").rstrip("/")
ARZEKA = {
    "BASE_URL": env("ARZEKA_BASE_URL", "https://pgw-test.fasoarzeka.bf/"),   # production : https://pgw.fasoarzeka.bf/
    "USERNAME": env("ARZEKA_USERNAME"),
    "PASSWORD": env("ARZEKA_PASSWORD"),
    "MERCHANT_ID": env("ARZEKA_MERCHANT_ID"),
    "HASH_SECRET": env("ARZEKA_HASH_SECRET"),
    "TIMEOUT": int(env("ARZEKA_TIMEOUT", "30")),
}

# ---- Django REST Framework ---------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    # L'authentification (sessions client / vendeur-admin + CSRF) est posée vue par vue par @api (voir shop/api.py)
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "EXCEPTION_HANDLER": "shop.api.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "UNAUTHENTICATED_USER": None,
}
SPECTACULAR_SETTINGS = {
    "TITLE": "AOS Multi-Service — API REST",
    "DESCRIPTION": "API JSON consommée par le frontend React. Authentification par session (cookie `aos_session`) ; "
                   "les requêtes d'écriture doivent envoyer l'en-tête `X-CSRFToken` (cookie `csrftoken`).",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
