"""
Django 日志配置模块

使用 ConcurrentRotatingFileHandler 替代 RotatingFileHandler，解决多进程/多线程环境下的日志文件锁定问题。
规范日志输出，同时保留终端输出以便调试。
"""

import os

from django.conf import settings

# 导入 ConcurrentRotatingFileHandler
try:
    from concurrent_log_handler import ConcurrentRotatingFileHandler
except ImportError:
    # 如果未安装 concurrent-log-handler，回退到标准库
    import logging.handlers
    ConcurrentRotatingFileHandler = logging.handlers.RotatingFileHandler

LOG_DIR = settings.LOG_DIR if hasattr(settings, 'LOG_DIR') else os.path.join(settings.BASE_DIR, 'log')
LOG_LEVEL = "DEBUG" if settings.DEBUG else 'INFO'

# 确保日志目录存在
os.makedirs(LOG_DIR, exist_ok=True)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[%(asctime)s: %(levelname)s/%(threadName)s:%(thread)d] [%(name)s:%(lineno)d] "
                      "[%(module)s:%(funcName)s]: %(message)s"
        },
        "simple": {
            "format": "[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s"
        },
        "detailed": {
            "format": "[%(asctime)s: %(levelname)s/%(threadName)s:%(thread)d] [%(name)s:%(lineno)d] "
                      "[%(module)s:%(funcName)s]: %(message)s\n%(pathname)s:%(lineno)d"
        }
    },
    "filters": {
        'require_debug_true': {
            '()': 'django.utils.log.RequireDebugTrue',
        },
    },
    "handlers": {
        # ============================================================================
        # 文件处理器（使用 ConcurrentRotatingFileHandler）
        # ============================================================================
        
        # 通用日志：记录所有级别的日志
        "default": {
            "level": "DEBUG",
            "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
            "filename": os.path.join(LOG_DIR, "all.log"),
            'maxBytes': 1024 * 1024 * 10,  # 10MB
            'backupCount': 10,
            'formatter': 'standard',
            'encoding': 'utf-8',
            'use_gzip': False,  # 不使用gzip压缩，提高性能
        },
        
        # 错误日志：只记录 ERROR 和 CRITICAL 级别
        "error": {
            "level": "ERROR",
            "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
            "filename": os.path.join(LOG_DIR, "error.log"),
            'maxBytes': 1024 * 1024 * 10,  # 10MB
            'backupCount': 10,
            'formatter': 'detailed',  # 使用详细格式，包含文件路径
            'encoding': 'utf-8',
            'use_gzip': False,
        },
        
        # 数据库日志：只在 DEBUG=True 时记录
        "db_handler": {
            "level": "DEBUG",
            "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
            'filters': ['require_debug_true'],
            "filename": os.path.join(LOG_DIR, "db.log"),
            'maxBytes': 1024 * 1024 * 5,  # 5MB
            'backupCount': 5,
            'formatter': 'standard',
            'encoding': 'utf-8',
            'use_gzip': False,
        },
        
        # ai_document_tool 专用日志（使用 ai_document_tool.log 而不是 yu.log）
        "ai_document_tool_handler": {
            "level": "DEBUG",
            "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
            "filename": os.path.join(LOG_DIR, "ai_document_tool.log"),
            'maxBytes': 1024 * 1024 * 20,  # 20MB
            'backupCount': 20,
            'formatter': 'standard',
            'encoding': 'utf-8',
            'use_gzip': False,
        },
        
        # ============================================================================
        # 终端处理器（保留输出，方便调试）
        # ============================================================================
        
        # 控制台输出：输出 INFO 及以上级别，使用简单格式
        "console": {
            "level": "INFO",  # 终端显示 INFO 及以上级别
            "class": "logging.StreamHandler",
            "formatter": "simple",  # 使用简单格式，减少终端输出长度
        },
    },
    "loggers": {
        # ============================================================================
        # 根 logger（默认配置）
        # ============================================================================
        '': {
            'handlers': ['default', 'error', 'console'],  # 保留 console，终端可见
            'level': LOG_LEVEL,
            'propagate': False
        },
        
        # ============================================================================
        # Django 内置 logger
        # ============================================================================
        'django': {
            'handlers': ['default', 'error', 'console'],
            'level': LOG_LEVEL,
            'propagate': False
        },
        'django.server': {
            'handlers': ['default', 'error', 'console'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
        'django.request': {
            'handlers': ['default', 'error', 'console'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
        'django.db.backends': {
            'handlers': ['db_handler', 'error'],  # 数据库日志不输出到终端
            'level': LOG_LEVEL,
            'propagate': False
        },
        
        # ============================================================================
        # 应用模块 logger（同时输出到文件和终端）
        # ============================================================================
        'ai_document_tool': {
            'handlers': ['ai_document_tool_handler', 'console', 'error'],  # 保留 console
            'level': 'DEBUG',
            'propagate': False
        },
        'ai_document_tool.services': {
            'handlers': ['ai_document_tool_handler', 'console', 'error'],  # 保留 console
            'level': 'DEBUG',
            'propagate': False
        },
        'ai_document_tool.services.url_discovery_service': {
            'handlers': ['ai_document_tool_handler', 'console', 'error'],  # 保留 console
            'level': 'DEBUG',
            'propagate': False
        },
        'ai_document_tool.console': {
            'handlers': ['ai_document_tool_handler', 'console', 'error'],  # 保留 console
            'level': 'DEBUG',
            'propagate': False
        },
        'app.core.tools.bocha_web_search': {
            'handlers': ['ai_document_tool_handler', 'console', 'error'],  # 保留 console
            'level': 'DEBUG',
            'propagate': False
        },
        
        # ============================================================================
        # Scrapy 相关 logger（只输出 ERROR 到文件，不输出到终端）
        # ============================================================================
        'scrapy': {
            'handlers': ['error'],  # 只记录 ERROR 级别到文件
            'level': 'WARNING',
            'propagate': False
        },
        'scrapy.spiders': {
            'handlers': ['error'],
            'level': 'WARNING',
            'propagate': False
        },
        'scrapy.crawler': {
            'handlers': ['error'],
            'level': 'WARNING',
            'propagate': False
        },
    }
}
