import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'ai_application.settings')

# 确保 Collector 注册
import ai_application.prometheus  # noqa

application = get_wsgi_application()
