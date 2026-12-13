import os

os.environ['SKIP_NACOS_CONFIG'] = '1'
os.environ['ENVIRONMENT'] = '0'
os.environ['CELERY_BROKER_URL'] = 'memory://'
os.environ['CELERY_RESULT_BACKEND'] = 'cache+memory://'

from .settings import *

SECRET_KEY = 'chat-service-offline-tests'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
CELERY_BROKER_URL = 'memory://'
CELERY_RESULT_BACKEND = 'cache+memory://'
WEB_TOKEN_RENEW_INTERVAL_SECONDS = 60
COLEARN_USER_LOGIN_EXP = 3600
DAYI_MAX_CONTEXT_TOKENS = 65536
OPENCLAW_MAX_CONTEXT_TOKENS = 65536
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'null': {'class': 'logging.NullHandler'}},
    'root': {'handlers': ['null']},
}
