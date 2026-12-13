"""OCR 统一结果结构，屏蔽百度与阿里云的响应差异。"""

from __future__ import annotations

from dataclasses import dataclass, field

PROVIDER_BAIDU = 'baidu'
PROVIDER_ALIYUN = 'aliyun'
SUPPORTED_PROVIDERS = (PROVIDER_BAIDU, PROVIDER_ALIYUN)
PROVIDER_LABELS = {
    PROVIDER_BAIDU: '百度',
    PROVIDER_ALIYUN: '阿里云',
}


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider, provider or '-')


@dataclass
class OcrResult:
    """一次 OCR 调用的统一结果。

    error_code 为 None 表示接口调用成功（lines 为空只说明图片里没识别到文字）。
    百度原始码会保留原样（可能是 int，也可能是 SDK 字符串码如 'SDK108'）；
    阿里云错误码统一加 'ALIYUN_' 前缀，避免两家码表混淆。
    """

    provider: str
    lines: list[str] = field(default_factory=list)
    error_code: int | str | None = None
    error_msg: str = ''
    switched: bool = False
    raw: dict | None = None

    @property
    def succeeded(self) -> bool:
        return self.error_code is None

    @property
    def text(self) -> str:
        return ' '.join(line for line in self.lines if line)

    def as_word_dicts(self) -> list[dict]:
        """兼容历史调用点 ``[i['words'] for i in res]`` 的用法。"""
        return [{'words': line} for line in self.lines]
