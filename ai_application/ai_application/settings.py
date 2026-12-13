import os
from pathlib import Path
import requests

from ai_application.env import env

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = env('DJANGO_SECRET_KEY')

ENV_LOCAL = 0
ENV_TEST = 1
ENV_PRODUCT = 2
ENV_PREVIEW = 3

DEBUG = int(os.environ.get("DEBUG", 1)) == 1
ENVIRONMENT = int(os.environ.get('ENVIRONMENT', 0))

if ENVIRONMENT == ENV_TEST:
    ALLOWED_HOSTS = ['ai-dev.yantucs.com','yantucs-ai-svc']
elif ENVIRONMENT == ENV_PRODUCT:
    ALLOWED_HOSTS = ['ai.yantucs.com','yantucs-ai-svc']
else:
    ALLOWED_HOSTS = ['*']

LOCAL_APPS = [
    'django_ext',
    'django_ext.logger',
    'django_ext.exceptions',
    'app',
    'zhizhou_pro',
    'openmaic_classroom',
]

THIRD_PARTY_APPS = [
    'corsheaders',  # CORS 跨域支持
    'rest_framework',
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    *THIRD_PARTY_APPS,
    *LOCAL_APPS,
]

DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024  # 50MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024  # 50MB

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',  # CORS 跨域中间件，必须放在第一位
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    # 'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'zhizhou_pro.web_api.middlewares.WebTokenRenewMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'zhizhou_pro.web_api.anti_scan_middleware.WebApiAntiScanMiddleware',  # Web API 防扫描
    'ai_application.middlewares.LoggerMiddleware',
]

if ENVIRONMENT != ENV_LOCAL:
    # MIDDLEWARE += ['django_jaeger_middleware.middleware.DjangoJaegerMiddleware', ]
    MIDDLEWARE += ['custom_jaeger.middleware.DjangoJaegerMiddleware', ]
    TRACER_SERVICE_NAME = 'yantucs-ai'

ROOT_URLCONF = 'ai_application.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'ai_application.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': env('DATABASES_NAME'),
        'USER': env('DATABASES_USER'),
        'PASSWORD': env('DATABASES_PASSWORD'),
        'HOST': env('DATABASES_HOST'),
        'PORT': env('DATABASES_PORT'),
        'OPTIONS': {
            'charset': 'utf8mb4',
            'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
        },
        'CONN_MAX_AGE': 300
    },
}

LANGUAGE_CODE = 'zh-Hans'
USE_I18N = True

TIME_ZONE = 'Asia/Shanghai'
USE_TZ = True

STATIC_URL = '/static/'

STATIC_ROOT = BASE_DIR.joinpath('collected_static')
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

DATA_UPLOAD_MAX_MEMORY_SIZE = 52428800  # 50MB
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DATETIME_FORMAT': '%Y-%m-%d %H:%M:%S',
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
    ),
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'zhizhou_pro.web_api.authentication.ZZProJWTAuthentication',
    ),
    "DEFAULT_RENDERER_CLASSES": (
        "rest_framework.renderers.JSONRenderer",
    ),
}

CORS_ALLOW_ALL_ORIGINS = True  # 允许所有来源
CORS_ALLOW_CREDENTIALS = False  # 允许所有来源时必须为 False

CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
    # 本地 HLS 播放验证通过 ngrok 请求密钥时，跳过 ngrok 的浏览器提示页。
    'ngrok-skip-browser-warning',
    'web-token',
    'admin-token',
    'teacher-token',
]
CORS_ALLOW_METHODS = [
    'DELETE',
    'GET',
    'OPTIONS',
    'PATCH',
    'POST',
    'PUT',
]
CORS_PREFLIGHT_MAX_AGE = 86400  # 预检请求缓存 24 小时
CORS_EXPOSE_HEADERS = ['X-Web-Token', 'web-token', 'X-Web-Token-Renew-State']

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        # 必选，格式为：redis://username:password@host:port(redis端口默认6379)/db
        # 无验证就是：redis://127.0.0.1:6379/1
        # 仅密码验证就是：redis://:password@127.0.0.1:6379/1
        # 完全验证就是：redis://username:password@127.0.0.1:6379/1
        "LOCATION": env('CACHE_REDIS_DEFAULT'),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "SERIALIZER": "django_redis.serializers.json.JSONSerializer",
        }
    },
    "sessions": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": env('CACHE_REDIS_SESSIONS'),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
        }
    },
    'local': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'TIMEOUT': 3600,
    }
}

CELERY_BROKER_URL = env('CELERY_BROKER_URL')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND')

DASHSCOPE_API_KEY = env('DASHSCOPE_API_KEY')
DEEPSEEK_API_KEY = env('DEEPSEEK_API_KEY')
DEEPSEEK_API_BASE = 'https://api.deepseek.com'
DOUBAO_API_KEY = env('DOUBAO_API_KEY')
DOUBAO_API_BASE = 'https://ark.cn-beijing.volces.com/api/v3'

TONGYI_API_BASE = 'https://dashscope.aliyuncs.com/compatible-mode/v1'

from .tracing import *

TRACING_CONFIG = {
    "sql": True,
    "celery": False,
    "redis": True,
    "httpx": True,
    "elasticsearch": True,
}

CHAT_APP2_MP_APP_NO = env('CHAT_APP2_MP_APP_NO') 

LLM_NETWORK_ERROR_ANSWER = '短暂的网络波动让我们暂时失联，若您之前的问题未能解决请重新提交问题，我们将全力以赴。'
SENSITIVE_ANSWER = '抱歉，超出我的知识范围，请重新提问。'

DINGTALK_WEBHOOK = env('DINGTALK_WEBHOOK')
DINGTALK_SECRET = env('DINGTALK_SECRET')
CHAT_APP2_DEMO_DINGTALK_WEBHOOK = env('CHAT_APP2_DEMO_DINGTALK_WEBHOOK')
CHAT_APP2_DEMO_DINGTALK_SECRET = env('CHAT_APP2_DEMO_DINGTALK_SECRET')

MODEL_SWITCH_DINGTALK_WEBHOOK = env('MODEL_SWITCH_DINGTALK_WEBHOOK')
MODEL_SWITCH_DINGTALK_SECRET = env('MODEL_SWITCH_DINGTALK_SECRET')

BAIDU_OCR_API_ID = env('BAIDU_OCR_API_ID')
BAIDU_OCR_API_KEY = env('BAIDU_OCR_API_KEY')
BAIDU_OCR_SECRET_KEY = env('BAIDU_OCR_SECRET_KEY')

OCR_PRIMARY_PROVIDER = (env('OCR_PRIMARY_PROVIDER') or 'baidu').strip().lower()
OCR_ALERT_MOBILES = ['15051567329', '18351173659','18795873976']

ALIYUN_OCR_ACCESS_KEY_ID = env('ALIYUN_OCR_ACCESS_KEY_ID')
ALIYUN_OCR_ACCESS_KEY_SECRET = env('ALIYUN_OCR_ACCESS_KEY_SECRET')
ALIYUN_OCR_ENDPOINT = 'ocr-api.cn-hangzhou.aliyuncs.com'

OSS_HTTP = env('OSS_HTTP')

JWT_ALGORITHM = 'HS256'

DAYI_TEXT_MODEL = env('DAYI_TEXT_MODEL')

DAYI_SCAN_MODEL = env('DAYI_SCAN_MODEL') or 'doubao-seed-2-0-lite-260428'
DAYI_MAX_CONTEXT_TOKENS = env('DAYI_MAX_CONTEXT_TOKENS')

WEB_TOKEN_RENEW_INTERVAL_SECONDS = env('WEB_TOKEN_RENEW_INTERVAL_SECONDS')

COLEARN_USER_LOGIN_EXP = env("COLEARN_USER_LOGIN_EXP")

COLEARN_FORCE_FAILOVER_ONCE = env('COLEARN_FORCE_FAILOVER_ONCE')

OPENCLAW_TOKEN = env("OPENCLAW_TOKEN")
OPENCLAW_AGENT_NUM_PER_GATEWAY = env("OPENCLAW_AGENT_NUM_PER_GATEWAY") or 150
OPENCLAW_MAX_CONTEXT_TOKENS = env("OPENCLAW_MAX_CONTEXT_TOKENS")
