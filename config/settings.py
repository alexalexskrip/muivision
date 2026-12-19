"""
Настройки проекта MUIVision — «Видеоплеер с ИИ-сурдопереводчиком».

Секреты и параметры окружения читаются из переменных окружения,
значения по умолчанию подходят только для локальной разработки.
"""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TESTING = len(sys.argv) > 1 and sys.argv[1] == 'test'


def load_env_file(path):
    """Локальные секреты из .env (КЛЮЧ=значение); переменные окружения важнее файла."""
    if not path.exists():
        return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        name, value = line.split('=', 1)
        os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


if not TESTING:  # тесты не зависят от локальных секретов и не ходят в сеть
    load_env_file(BASE_DIR / '.env')


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).lower() in ('1', 'true', 'yes', 'on')


SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-dev-only-change-me-in-production',
)
DEBUG = env_bool('DJANGO_DEBUG', True)
if not DEBUG and SECRET_KEY.startswith('django-insecure-') and not TESTING:
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured('На сервере задайте DJANGO_SECRET_KEY в .env (см. README.md)')
ALLOWED_HOSTS = [h.strip() for h in os.environ.get('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if h.strip()]
# Адреса сайта со схемой, если он открывается не по localhost: http://192.168.1.10:8000,https://video.muiv.ru
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()]
# Раздавать /static/ и /media/ самим Django (тестовый сервер без nginx). С nginx — false.
SERVE_FILES = env_bool('DJANGO_SERVE_FILES', DEBUG)
# За nginx с HTTPS: nginx передаёт X-Forwarded-Proto
if env_bool('DJANGO_BEHIND_HTTPS_PROXY'):
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    # Приложения проекта
    'apps.accounts',   # пользователи, роли, регистрация
    'apps.catalog',    # институты, курсы, уроки, категории
    'apps.videos',     # видео, плеер, прогресс, закладки
    'apps.ai',         # ASR, глоссирование, сурдоперевод
    'apps.api',        # REST API
    'apps.analytics',  # просмотры, метрики, отчёты
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.template.context_processors.media',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.catalog.context_processors.sidebar',
                'apps.accounts.context_processors.badges',
            ],
            'builtins': ['apps.catalog.templatetags.ui', 'django.contrib.humanize.templatetags.humanize'],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# База данных: SQLite для разработки, PostgreSQL — если задан DB_ENGINE=postgresql
if os.environ.get('DB_ENGINE') == 'postgresql':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('DB_NAME', 'muivision'),
            'USER': os.environ.get('DB_USER', 'muivision'),
            'PASSWORD': os.environ.get('DB_PASSWORD', ''),
            'HOST': os.environ.get('DB_HOST', 'localhost'),
            'PORT': os.environ.get('DB_PORT', '5432'),
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            # фоновая обработка пишет в БД параллельно с веб-запросами
            'OPTIONS': {'timeout': 20},
        }
    }

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTH_USER_MODEL = 'accounts.User'

# Регистрация только с университетской почтой; пустое значение — любые домены
UNIVERSITY_EMAIL_DOMAINS = [
    d.strip().lower() for d in os.environ.get('UNIVERSITY_EMAIL_DOMAINS', 'muiv.ru').split(',') if d.strip()
]

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'home'


# Локализация: интерфейс на русском
LANGUAGE_CODE = 'ru'
# Пока только русский; другие языки добавляются сюда (архитектурная готовность)
LANGUAGES = [('ru', 'Русский')]
LOCALE_PATHS = [BASE_DIR / 'locale']
TIME_ZONE = 'Europe/Moscow'
USE_I18N = True
USE_TZ = True


# Статика и медиа
STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Ошибки сервера — в консоль (journalctl / окно сервера), без отправки писем
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
    'loggers': {'apps': {'handlers': ['console'], 'level': 'INFO', 'propagate': False}},
}

# Загрузка видео: форматы и лимит размера
VIDEO_ALLOWED_EXTENSIONS = ['mp4', 'mov', 'avi', 'mkv']
VIDEO_MAX_UPLOAD_SIZE = 10 * 1024 ** 3  # 10 ГБ
FFMPEG_BINARY = os.environ.get('FFMPEG_BINARY', 'ffmpeg')
FFPROBE_BINARY = os.environ.get('FFPROBE_BINARY', 'ffprobe')

# Адаптивный поток HLS: (высота, битрейт видео, битрейт звука), до 1080p
HLS_RENDITIONS = [
    (360, '800k', '96k'),
    (720, '2800k', '128k'),
    (1080, '5000k', '192k'),
]
HLS_SEGMENT_SECONDS = 6

# Обработка видео:
#   thread — в фоновом потоке веб-сервера (удобно для разработки);
#   worker — отдельным процессом `py manage.py process_videos` (для боевого режима);
#   sync   — сразу в запросе (для тестов).
VIDEO_PROCESSING_MODE = os.environ.get('VIDEO_PROCESSING_MODE', 'thread')

# Загрузка по частям с докачкой: временные файлы вне MEDIA_ROOT (не раздаются веб-сервером)
UPLOAD_TMP_DIR = Path(os.environ.get('UPLOAD_TMP_DIR', BASE_DIR / 'var' / 'uploads'))
UPLOAD_CHUNK_SIZE = 5 * 1024 * 1024  # 5 МБ
UPLOAD_SESSION_TTL_HOURS = 48

# ИИ-модуль
WHISPER_MODEL = os.environ.get('WHISPER_MODEL', 'small')
WHISPER_DEVICE = os.environ.get('WHISPER_DEVICE', 'cpu')
# whisper — faster-whisper; stub — заглушка без модели (тесты, слабые машины)
ASR_ENGINE = os.environ.get('ASR_ENGINE', 'whisper')

# Языковая модель (OpenAI-совместимый API) для перевода субтитров в глоссы РЖЯ.
# Ключ — только в .env или переменных окружения, не в коде.
LLM_API_KEY = os.environ.get('LLM_API_KEY', '')
LLM_BASE_URL = os.environ.get('LLM_BASE_URL', '').rstrip('/')
LLM_MODEL = os.environ.get('LLM_MODEL', '')
LLM_TIMEOUT = int(os.environ.get('LLM_TIMEOUT', '120'))
LLM_BATCH = int(os.environ.get('LLM_BATCH', '20'))        # реплик в одном запросе
LLM_WORKERS = int(os.environ.get('LLM_WORKERS', '3'))     # параллельных запросов
# llm — языковая модель (при ошибке — правила); rules — только правила
GLOSS_ENGINE = os.environ.get('GLOSS_ENGINE', 'llm' if LLM_API_KEY and LLM_BASE_URL and LLM_MODEL else 'rules')

# Письма (сброс пароля): без SMTP_HOST печатаются в консоль сервера, с ним — уходят через почтовый сервер
if os.environ.get('SMTP_HOST'):
    MAILERS = {'default': {
        'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
        'OPTIONS': {
            'host': os.environ['SMTP_HOST'],
            'port': int(os.environ.get('SMTP_PORT', '587')),
            'username': os.environ.get('SMTP_USER') or None,
            'password': os.environ.get('SMTP_PASSWORD') or None,
            'use_tls': env_bool('SMTP_USE_TLS', True),
            'timeout': 20,
        },
    }}
else:
    MAILERS = {'default': {'BACKEND': 'django.core.mail.backends.console.EmailBackend'}}
    # тестовый сервер без почты — сознательный выбор, не ошибка check --deploy
    SILENCED_SYSTEM_CHECKS = ['mail.E001']
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'MUIVision <noreply@muiv.ru>')
