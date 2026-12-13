"""OCR 重试上限与百度错误码。

基准文档：https://cloud.baidu.com/doc/OCR/s/dk3h7y5vr

1. ``QUOTA_CODES`` 额度/用量耗尽（17/19/216604）：重试后仍命中时闩锁到阿里云。
   这是本次迁移的预期触发点。
2. ``SKIP_FALLBACK_CODES`` 表示图片或参数有问题，业务调用直接停止重试和兜底，并发输入异常告警。

其余百度错误在重试耗尽后由阿里云兜底。
阿里云作为主用或兜底时，均在重试耗尽且仍失败后告警。
"""

from __future__ import annotations

MAX_RETRIES = 3

# 额度耗尽类：线上实证 17 = 余额/免费额度用完；216604 = 可用配额不足
QUOTA_CODES = frozenset({
    '17',       # 每天请求量/免费额度超限
    '19',       # 请求总量超限（次数包用完）
    '216604',   # Insufficient available quota
})

# 图片/参数问题：换 provider 同样失败，白烧阿里云额度
SKIP_FALLBACK_CODES = frozenset({
    '216200',   # 图片为空
    '216201',   # 图片格式错误
    '216202',   # 图片大小错误
    '216205',   # 请求体过大
    '282100',   # 图片压缩转码错误
    '282110',   # url 参数不存在
    '282111',   # url 格式非法
    '282114',   # url 长度超过限制
})

CODE_NAMES = {
    '17': '请求量/额度超限',
    '19': '请求总量超限（次数包用完）',
    '216604': '可用配额不足',
    'SDK108': 'SDK 连接或读取超时',
    'SDK_EXCEPTION': '调用抛出异常',
}


def normalize_code(code) -> str:
    """错误码统一成大写字符串：aip SDK 会返回 'SDK108' 这类字符串码。"""
    return str(code).strip().upper()


def is_quota_code(code) -> bool:
    """额度耗尽 → 闩锁到阿里云。"""
    return normalize_code(code) in QUOTA_CODES


def should_fallback(code) -> bool:
    """是否值得用阿里云再试一次（仅百度侧判）。"""
    return normalize_code(code) not in SKIP_FALLBACK_CODES


def code_name(code) -> str:
    return CODE_NAMES.get(normalize_code(code), '')
