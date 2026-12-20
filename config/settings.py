from pathlib import Path
import os
import re
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name, default=0):
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def _env_list(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


DJANGO_ENV = os.getenv("DJANGO_ENV", "development").strip().lower()
IS_PRODUCTION = DJANGO_ENV in {"production", "prod"}
DEBUG = _env_bool("DJANGO_DEBUG", default=not IS_PRODUCTION)
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if IS_PRODUCTION and (not SECRET_KEY or SECRET_KEY in {"dev-only-change-me", "change-me-in-development"}):
    raise ImproperlyConfigured("Defina DJANGO_SECRET_KEY forte e exclusiva em produção.")
if not SECRET_KEY:
    SECRET_KEY = "dev-only-change-me"  # apenas desenvolvimento local/testes
ALLOWED_HOSTS = _env_list("DJANGO_ALLOWED_HOSTS", "" if IS_PRODUCTION else "localhost,127.0.0.1")
if IS_PRODUCTION and not ALLOWED_HOSTS:
    raise ImproperlyConfigured("Defina DJANGO_ALLOWED_HOSTS em produção.")
CSRF_TRUSTED_ORIGINS = _env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
SECURE_SSL_REDIRECT = _env_bool("DJANGO_SECURE_SSL_REDIRECT", default=IS_PRODUCTION)
SESSION_COOKIE_SECURE = _env_bool("DJANGO_SESSION_COOKIE_SECURE", default=IS_PRODUCTION)
CSRF_COOKIE_SECURE = _env_bool("DJANGO_CSRF_COOKIE_SECURE", default=IS_PRODUCTION)
SECURE_HSTS_SECONDS = _env_int("DJANGO_SECURE_HSTS_SECONDS", 31536000 if IS_PRODUCTION else 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", default=IS_PRODUCTION)
SECURE_HSTS_PRELOAD = _env_bool("DJANGO_SECURE_HSTS_PRELOAD", default=False)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = os.getenv("DJANGO_SECURE_REFERRER_POLICY", "same-origin")
X_FRAME_OPTIONS = "DENY"
USE_X_FORWARDED_HOST = _env_bool("DJANGO_USE_X_FORWARDED_HOST", default=False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if _env_bool("DJANGO_TRUST_PROXY_SSL_HEADER") else None

# Antecedências em minutos. Padrão 0 = sem antecedência comercial imposta;
# confirmar com a barbearia antes de ativar valores maiores em produção.
BOOKING_MIN_LEAD_MINUTES = _env_int("BOOKING_MIN_LEAD_MINUTES", 0)
CANCEL_MIN_LEAD_MINUTES = _env_int("CANCEL_MIN_LEAD_MINUTES", 0)
RESCHEDULE_MIN_LEAD_MINUTES = _env_int("RESCHEDULE_MIN_LEAD_MINUTES", 0)

# Em desenvolvimento, o console apenas imprime o e-mail no terminal.
EMAIL_BACKEND = os.getenv(
    "DJANGO_EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend" if IS_PRODUCTION else "django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = os.getenv("DJANGO_EMAIL_HOST", "")
EMAIL_PORT = _env_int("DJANGO_EMAIL_PORT", 587)
EMAIL_HOST_USER = os.getenv("DJANGO_EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = _env_bool("DJANGO_EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = _env_bool("DJANGO_EMAIL_USE_SSL", default=False)
DEFAULT_FROM_EMAIL = os.getenv("DJANGO_DEFAULT_FROM_EMAIL", "Dom Gordons <no-reply@example.com>")
PASSWORD_RESET_TIMEOUT = _env_int("DJANGO_PASSWORD_RESET_TIMEOUT", 60 * 60 * 24)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts",
    "apps.catalog",
    "apps.scheduling",
    "apps.site",
    "apps.dashboard",
    "apps.agent_api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "apps.dashboard.context_processors.barber_panel_access",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"

database_url = os.getenv("DATABASE_URL")
if database_url:
    try:
        parsed_database_url = urlparse(database_url)
        database_parts = {
            "name": parsed_database_url.path.lstrip("/"),
            "user": parsed_database_url.username or "",
            "password": parsed_database_url.password or "",
            "host": parsed_database_url.hostname or "",
            "port": str(parsed_database_url.port or 5432),
        }
    except ValueError:
        # Compatibilidade com URLs legadas que usam colchetes na senha.
        match = re.match(r"^postgres(?:ql)?://([^:]+):(.*)@([^:/]+):(\d+)/([^?]+)", database_url)
        if not match:
            raise
        database_parts = {
            "user": match.group(1), "password": match.group(2),
            "host": match.group(3), "port": match.group(4), "name": match.group(5),
        }
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": database_parts["name"],
        "USER": database_parts["user"],
        "PASSWORD": database_parts["password"],
        "HOST": database_parts["host"],
        "PORT": database_parts["port"],
        "OPTIONS": {"sslmode": "require"},
    }}
else:
    DATABASES = {"default": {
        "ENGINE": os.getenv("DB_ENGINE", "django.db.backends.sqlite3"),
        "NAME": os.getenv("DB_NAME", str(BASE_DIR / "db.sqlite3")),
        "USER": os.getenv("DB_USER", ""),
        "PASSWORD": os.getenv("DB_PASSWORD", ""),
        "HOST": os.getenv("DB_HOST", ""),
        "PORT": os.getenv("DB_PORT", ""),
    }}

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
STATIC_URL = os.getenv("DJANGO_STATIC_URL", "static/")
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "/entrar/"
LOGIN_REDIRECT_URL = "/conta/"
LOGOUT_REDIRECT_URL = "/"


# Agente n8n (servidor-a-servidor). Valores reais só no ambiente, nunca no Git.
# AGENT_INTERNAL_TOKEN: n8n -> Django, header Authorization: Bearer <token>.
# AGENT_WEBHOOK_SECRET: Django -> n8n, header x-agent-secret (usado quando o
# chat do site chamar o webhook do n8n; as APIs abaixo não expõem esse valor).
AGENT_INTERNAL_TOKEN = os.getenv("AGENT_INTERNAL_TOKEN", "")
AGENT_WEBHOOK_SECRET = os.getenv("AGENT_WEBHOOK_SECRET", "")
AGENT_API_RATE_LIMIT_PER_MINUTE = _env_int("AGENT_API_RATE_LIMIT_PER_MINUTE", 120)
# Chat do site: com URL+segredo usa n8n; sem eles usa fallback local do Django.
N8N_AGENT_WEBHOOK_URL = os.getenv("N8N_AGENT_WEBHOOK_URL", "")
AGENT_CHAT_TIMEOUT_SECONDS = _env_int("AGENT_CHAT_TIMEOUT_SECONDS", 12) or 12
AGENT_CHAT_RATE_LIMIT_PER_MINUTE = _env_int("AGENT_CHAT_RATE_LIMIT_PER_MINUTE", 20)

# Informações públicas devolvidas ao agente. Só marque confirmado após a
# barbearia validar endereço, canais e expediente reais.
BUSINESS_NAME = os.getenv("BUSINESS_NAME", "Dom Gordons")
BUSINESS_ADDRESS = os.getenv("BUSINESS_ADDRESS", "R. Caiçara do Rio do Vento, 322 - Parque Cisper")
BUSINESS_PHONE = os.getenv("BUSINESS_PHONE", "")
BUSINESS_EMAIL = os.getenv("BUSINESS_EMAIL", "")
BUSINESS_WHATSAPP = os.getenv("BUSINESS_WHATSAPP", "")
BUSINESS_INFO_CONFIRMED = _env_bool("BUSINESS_INFO_CONFIRMED", default=False)
