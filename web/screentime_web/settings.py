# SPDX-License-Identifier: GPL-3.0-or-later
"""Development and access-restricted HTTPS preview settings."""
from pathlib import Path
from urllib.parse import urlsplit
import re
from .configuration import load

CONFIG = load()

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = CONFIG.get("SECRET", "")
if not SECRET_KEY or SECRET_KEY == "REPLACE_WITH_RANDOM_SECRET":
    raise RuntimeError("Set SCREENTIME_WEB_SECRET to a private random value")
DEBUG = False
ALLOWED_HOSTS = CONFIG.get(
    "ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]"
).split(",")
ALLOWED_HOSTS = [host.strip() for host in ALLOWED_HOSTS if host.strip()]
if not ALLOWED_HOSTS or any(host == "*" or host.startswith(".") for host in ALLOWED_HOSTS):
    raise RuntimeError("SCREENTIME_WEB_ALLOWED_HOSTS must name explicit hosts")
HTTPS_PREVIEW = CONFIG.get("HTTPS", "0")
if HTTPS_PREVIEW not in ("0", "1"):
    raise RuntimeError("SCREENTIME_WEB_HTTPS must be 0 or 1")
TRUST_PROXY = CONFIG.get("TRUST_PROXY", "0")
if TRUST_PROXY not in ("0", "1") or (TRUST_PROXY == "1" and HTTPS_PREVIEW != "1"):
    raise RuntimeError("SCREENTIME_WEB_TRUST_PROXY requires HTTPS=1 and must be 0 or 1")
if TRUST_PROXY == "1":
    # Direct mod_wsgi never trusts client-supplied forwarding headers.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if HTTPS_PREVIEW == "1":
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
ROOT_URLCONF = "screentime_web.urls"
WSGI_APPLICATION = "screentime_web.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "portal",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "portal.security.SessionEpochMiddleware",
    "portal.middleware.ParentLanguageMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "portal.app_guard.AppGuardMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "portal.context_processors.project_links",
        "portal.context_processors.browser_session",
    ]},
}]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": CONFIG.get("DB_NAME", "screentime_web_dev"),
    "USER": CONFIG.get("DB_USER", "screentime_web_dev"),
    "PASSWORD": CONFIG.get("DB_PASSWORD", ""),
    "HOST": CONFIG.get("DB_HOST", "127.0.0.1"),
    "PORT": CONFIG.get("DB_PORT", "5432"),
}}
AUTH_PASSWORD_VALIDATORS = [{"NAME": "django.contrib.auth.password_validation." + name}
    for name in ("UserAttributeSimilarityValidator", "MinimumLengthValidator",
                 "CommonPasswordValidator", "NumericPasswordValidator")]
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("de", "Deutsch")]
TIME_ZONE = CONFIG.get("TIME_ZONE", "Europe/Berlin")
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = Path(CONFIG.get("STATIC_ROOT", str(BASE_DIR / "staticfiles")))
FILE_UPLOAD_PERMISSIONS = 0o644
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o755
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
SCREENTIME_LEDGER = CONFIG.get("LEDGER", "")
# This development adapter is deliberately limited to an explicitly named
# disposable local ledger. HTTPS does not make this a production service.
COOKIE_PATH = CONFIG.get("COOKIE_PATH", "/")
if not re.fullmatch(r"/(?:[A-Za-z0-9_-]+/)*", COOKIE_PATH):
    raise RuntimeError("COOKIE_PATH must be / or a slash-terminated URL prefix")
SESSION_COOKIE_PATH = CSRF_COOKIE_PATH = LANGUAGE_COOKIE_PATH = COOKIE_PATH
# Django message cookies use SESSION_COOKIE_PATH. Distinct names prevent
# existing root-scoped cookies shadowing the new prefix-scoped cookies.
if COOKIE_PATH != "/":
    SESSION_COOKIE_NAME = "zeitfarm_sessionid"
    CSRF_COOKIE_NAME = "zeitfarm_csrftoken"
    LANGUAGE_COOKIE_NAME = "zeitfarm_language"
# Project information is public; legal links are opt-in for each operator.
PROJECT_URL = CONFIG.get("PROJECT_URL", "https://zeitfarm.de/")
IMPRINT_URL = CONFIG.get("IMPRINT_URL", "")
PRIVACY_URL = CONFIG.get("PRIVACY_URL", "")
for link in (PROJECT_URL, IMPRINT_URL, PRIVACY_URL):
    if link:
        parsed = urlsplit(link)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or any(c.isspace() for c in link):
            raise RuntimeError("Project and legal links must be absolute HTTPS URLs")
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"

# Explicit opt-in; never fall back to demo data when a remote authority fails.
SCREENTIME_AUTHORITY = CONFIG.get("AUTHORITY", "local")
if SCREENTIME_AUTHORITY not in ("local", "mqtt"):
    raise RuntimeError("AUTHORITY must be local or mqtt")
SCREENTIME_WEB_BROKER = {}
if SCREENTIME_AUTHORITY == "mqtt":
    if SCREENTIME_LEDGER:
        raise RuntimeError("Unset LEDGER in MQTT mode; select exactly one authority")
    SCREENTIME_WEB_BROKER = {
        "host": CONFIG.get("MQTT_HOST", ""),
        "port": int(CONFIG.get("MQTT_PORT", "8883")),
        "ca_file": CONFIG.get("MQTT_CA", ""),
        "cert_file": CONFIG.get("MQTT_CERT", ""),
        "key_file": CONFIG.get("MQTT_KEY", ""),
    }
    if not all(SCREENTIME_WEB_BROKER.values()) or not 1 <= SCREENTIME_WEB_BROKER["port"] <= 65535:
        raise RuntimeError("MQTT authority requires host, port, CA, certificate and key")

DEVICE_PAIRING = CONFIG.get("DEVICE_PAIRING", "0")
if DEVICE_PAIRING not in ("0", "1"):
    raise RuntimeError("DEVICE_PAIRING must be 0 or 1")
SCREENTIME_DEVICE_PAIRING = DEVICE_PAIRING == "1"
SCREENTIME_PAIR_SOCKET = CONFIG.get("PAIR_SOCKET", "")
if SCREENTIME_PAIR_SOCKET and not Path(SCREENTIME_PAIR_SOCKET).is_absolute():
    raise RuntimeError("PAIR_SOCKET must be an absolute local Unix socket path")

# A dedicated production-safe warning, without the raw CSRF reason or headers.
CSRF_FAILURE_VIEW = "portal.csrf.csrf_failure"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"csrf_console": {"class": "logging.StreamHandler", "level": "WARNING"}},
    "loggers": {"portal.csrf": {"handlers": ["csrf_console"], "level": "WARNING", "propagate": False}},
}
