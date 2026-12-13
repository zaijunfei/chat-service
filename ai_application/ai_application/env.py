import os

from .nacos import nacos


# Docker 构建期间仅需收集静态文件，不应依赖运行时 Nacos 配置。
NACOS_SETTINGS = {} if os.environ.get('SKIP_NACOS_CONFIG') == '1' else nacos.get_json_config()


def env(key: str):
    return NACOS_SETTINGS.get(key, '')
