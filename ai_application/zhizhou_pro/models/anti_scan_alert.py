"""防扫描 - 告警记录 & 配置"""
import logging

from django.core.cache import cache
from django.db import models

from app.models import BaseModel

logger = logging.getLogger(__name__)


# ── 告警记录 ──

class ZZAntiScanAlertLog(BaseModel):
    """防扫描告警记录表"""

    ip = models.CharField('IP地址', max_length=64, db_index=True)
    user_id = models.CharField('用户标识', max_length=64, default='')
    reason = models.CharField('触发原因', max_length=32)
    ban_duration = models.IntegerField('封禁时长(秒)', default=300)
    path = models.CharField('请求路径', max_length=512, default='')
    trigger_count = models.IntegerField('触发时的请求计数', default=0)
    threshold = models.IntegerField('触发阈值', default=0)
    window = models.IntegerField('统计窗口期(秒)', default=0)
    notified = models.BooleanField('是否已发送钉钉通知', default=False)

    class Meta:
        db_table = 'zz_pro_anti_scan_alert_log'
        verbose_name = '防扫描告警记录'
        verbose_name_plural = verbose_name
        ordering = ['-id']

    REASON_LABELS = {
        'burst': '突发高频请求',
        'auth_rate': '认证接口频率超限',
        'anon_rate': '未登录接口频率超限',
        '404_scan': '404扫描探测',
        'user_rate': '用户请求频率超限',
    }

    @classmethod
    def get_reason_label(cls, reason: str) -> str:
        return cls.REASON_LABELS.get(reason, reason)


# ── 配置（数据库存储，cache 加速）──

CONFIG_CACHE_KEY = 'anti_scan:config'
CONFIG_CACHE_TIMEOUT = 3600


class ZZAntiScanConfig(BaseModel):
    """防扫描配置表（单行配置）"""

    enabled = models.BooleanField('是否启用', default=True)
    global_rate = models.IntegerField('已登录用户窗口期最大请求数', default=60)
    global_window = models.IntegerField('已登录用户窗口期(秒)', default=10)
    anon_rate = models.IntegerField('未登录业务接口窗口期最大请求数', default=200)
    anon_window = models.IntegerField('未登录业务接口窗口期(秒)', default=10)
    auth_rate = models.IntegerField('认证接口窗口期最大请求数', default=60)
    auth_window = models.IntegerField('认证接口窗口期(秒)', default=60)
    threshold_404 = models.IntegerField('404次数阈值', default=30)
    window_404 = models.IntegerField('404计数窗口期(秒)', default=60)
    burst_rate = models.IntegerField('突发检测1秒最大请求数', default=100)
    ban_duration = models.IntegerField('封禁时长(秒)', default=300)

    class Meta:
        db_table = 'zz_pro_anti_scan_config'
        verbose_name = '防扫描配置'
        verbose_name_plural = verbose_name

    _FIELD_TO_SETTING = {
        'enabled': 'ANTI_SCAN_ENABLED',
        'global_rate': 'ANTI_SCAN_GLOBAL_RATE',
        'global_window': 'ANTI_SCAN_GLOBAL_WINDOW',
        'anon_rate': 'ANTI_SCAN_ANON_RATE',
        'anon_window': 'ANTI_SCAN_ANON_WINDOW',
        'auth_rate': 'ANTI_SCAN_AUTH_RATE',
        'auth_window': 'ANTI_SCAN_AUTH_WINDOW',
        'threshold_404': 'ANTI_SCAN_404_THRESHOLD',
        'window_404': 'ANTI_SCAN_404_WINDOW',
        'burst_rate': 'ANTI_SCAN_BURST_RATE',
        'ban_duration': 'ANTI_SCAN_BAN_DURATION',
    }

    @classmethod
    def get_config(cls) -> dict:
        """获取配置，优先 cache，miss 时查库回填"""
        config = cache.get(CONFIG_CACHE_KEY)
        if config is not None:
            return config
        config = cls._load_from_db()
        cache.set(CONFIG_CACHE_KEY, config, timeout=CONFIG_CACHE_TIMEOUT)
        return config

    @classmethod
    def refresh_cache(cls):
        """手动刷新缓存（修改配置后调用，立即生效）"""
        config = cls._load_from_db()
        cache.set(CONFIG_CACHE_KEY, config, timeout=CONFIG_CACHE_TIMEOUT)
        return config

    @classmethod
    def _load_from_db(cls) -> dict:
        """从数据库加载配置，无记录或异常时用字段默认值兜底"""
        defaults = {
            'ANTI_SCAN_ENABLED': True,
            'ANTI_SCAN_GLOBAL_RATE': 60,
            'ANTI_SCAN_GLOBAL_WINDOW': 10,
            'ANTI_SCAN_ANON_RATE': 200,
            'ANTI_SCAN_ANON_WINDOW': 10,
            'ANTI_SCAN_AUTH_RATE': 60,
            'ANTI_SCAN_AUTH_WINDOW': 60,
            'ANTI_SCAN_404_THRESHOLD': 30,
            'ANTI_SCAN_404_WINDOW': 60,
            'ANTI_SCAN_BURST_RATE': 100,
            'ANTI_SCAN_BAN_DURATION': 300,
        }
        try:
            obj = cls.objects.filter(is_deleted=False).order_by('-id').first()
            if obj is None:
                return defaults
            for field_name, setting_name in cls._FIELD_TO_SETTING.items():
                defaults[setting_name] = getattr(obj, field_name)
            return defaults
        except Exception as e:
            logger.error(f'[AntiScan] Failed to load config from DB: {e}')
            return defaults
