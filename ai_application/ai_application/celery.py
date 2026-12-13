import sys
if 'worker' in sys.argv and '--pool=gevent' in sys.argv:
    from gevent import monkey
    monkey.patch_all()  # 必须在导入其他模块前调用！
    print(f"import_monkey_patch success")
import os
from celery import Celery
from celery.schedules import crontab
from django.conf import settings
from kombu import Queue, Exchange
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'ai_application.settings')
# 创建 Celery 实例
app = Celery('ai_application')
# 使用你的 Django settings
app.config_from_object('django.conf:settings', namespace='CELERY')
# 自动从所有已注册的 Django app 中加载任务模块
app.autodiscover_tasks()
app.conf.broker_connection_retry_on_startup = True
# 进程池可以同时运行进程数量
app.conf.CELERYD_CONCURRENCY = 10
# 限制每个工作进程（worker）在重启之前可以处理的最大任务数。
app.conf.max_tasks_per_child = 100
# 使用 Django 的时区设置
app.conf.enable_utc = False
app.conf.timezone = "Asia/Shanghai"

# 特定目录的定时任务需要配置imports
app.conf.imports = [
    "app.tasks.auto_check_colearn_user_growth_alert",
    "app.tasks.chat_app2_topic_task",
    "zhizhou_pro.tasks.archiving_task",
    "zhizhou_pro.tasks.malicious_scan_task",
    "zhizhou_pro.tasks.note_generation_task",
    "zhizhou_pro.tasks.openclaw_capacity_task",
    "zhizhou_pro.tasks.planning_profile_extract_task",
    "zhizhou_pro.tasks.wrong_question_collection_task",
]
