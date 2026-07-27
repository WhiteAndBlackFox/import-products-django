"""
Django settings for djangoproject project.

Backend-only товарная аналитика: без фронтенда, без Django Admin, без HTML.
"""

import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-%q33s4a=jr#(u75qqqo((kp))&nj9+_s*w=!2=(^)o&lup4h1)",
)

DEBUG = os.environ.get("DJANGO_DEBUG", "false").lower() == "true"

ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",") if h]


# Application definition
# Без admin/messages/staticfiles сервис не рендерит HTML и не отдаёт статику.

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "items",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "djangoproject.urls"

TEMPLATES: list = []

WSGI_APPLICATION = "djangoproject.wsgi.application"


# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "items"),
        "USER": os.environ.get("POSTGRES_USER", "items"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "items"),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# Cache Redis, нативный backend Django (без django-redis).
# Отдельный логический DB-индекс от Celery broker/backend, чтобы ключи не пересекались.

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.environ.get("CACHE_REDIS_URL", "redis://redis:6379/1"),
    }
}


# Password validation auth app оставлен в INSTALLED_APPS (нужен contenttypes/permissions
# для служебных нужд DRF), но сервис не выдаёт форм регистрации, поэтому валидаторы не критичны.
AUTH_PASSWORD_VALIDATORS: list = []


# Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# Django REST Framework только JSON, без Browsable API (не нужен HTML/шаблоны).

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PAGINATION_CLASS": "items.pagination.DefaultPageNumberPagination",
    "PAGE_SIZE": 50,
}


# Celery брокер и result backend на Redis (DB-индекс 0, отдельно от кэша).

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://redis:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://redis:6379/0")
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE

CELERY_BEAT_SCHEDULE_MINUTES = int(os.environ.get("CELERY_BEAT_SCHEDULE_MINUTES", "60"))
CELERY_BEAT_SCHEDULE = {
    "scheduled-item-import": {
        "task": "items.tasks.import_items_task",
        "schedule": timedelta(minutes=CELERY_BEAT_SCHEDULE_MINUTES),
    },
}


# Импорт: публичный CSV по HTTP, иначе fallback на data/mock_data.csv.
# По умолчанию пусто -> импортёр всегда работает через локальный fallback.
IMPORT_SOURCE_URL = os.environ.get("IMPORT_SOURCE_URL", "")
IMPORT_CHUNK_SIZE = int(os.environ.get("IMPORT_CHUNK_SIZE", "50000"))
IMPORT_DATA_DIR = BASE_DIR / "data"


# Logging консоль (stdout, докер-стандарт). Sentry подключается одной env-переменной
# SENTRY_DSN, без установки sentry_sdk сейчас: если пакета нет, интеграция тихо
# пропускается с предупреждением, а не падает на dictConfig.

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "items": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}

SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.logging import LoggingIntegration

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[LoggingIntegration(level=None, event_level="ERROR")],
            traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0")),
        )
    except ImportError:
        import logging

        logging.getLogger("items").warning(
            "SENTRY_DSN задан, но пакет sentry_sdk не установлен интеграция пропущена."
        )
