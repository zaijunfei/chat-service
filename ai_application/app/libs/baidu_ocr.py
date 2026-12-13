"""百度 OCR 调用入口（兼容层）。

历史调用点继续使用 ``BaiduOcr().basic_accurate()``，返回结构 ``[{'words': str}]`` 保持
不变；内部统一走 ``OcrService``：provider 路由、单次兜底、额度码闩锁与告警。

新代码请使用 ``basic_accurate_ex()`` 获取带错误码与 provider 信息的 ``OcrResult``。
"""

from __future__ import annotations

from app.libs.ocr.baidu_provider import BaiduProvider
from app.libs.ocr.ocr_service import OcrService
from app.libs.ocr.types import OcrResult


class BaiduOcr:

    def __init__(self):
        self._client = None

    @property
    def client(self):
        """供探针直连的 SDK 客户端（懒加载，避免业务链路多建一个客户端）。"""
        if self._client is None:
            self._client = BaiduProvider.build_client()
        return self._client

    def basic_accurate_ex(
            self,
            image_file=None,
            image_file_url=None,
            options=None,
            *,
            scene: str = 'BaiduOcr',
            user_id: int | str | None = None,
            message_no: str | None = None,
    ) -> OcrResult:
        """返回结构化结果；实际 provider 可能是阿里云（闩锁或兜底）。"""
        return OcrService.recognize(
            image_file=image_file,
            image_file_url=image_file_url,
            scene=scene,
            options=options,
            user_id=user_id,
            message_no=message_no,
        )

    def basic_accurate(
            self,
            image_file=None,
            image_file_url=None,
            options=None,
            *,
            scene: str = 'BaiduOcr',
            user_id: int | str | None = None,
            message_no: str | None = None,
    ) -> list[dict]:
        """通用文字识别（高精度版），保持历史返回结构 ``[{'words': str}]``。

        https://cloud.baidu.com/doc/OCR/s/7kibizyfm
        """
        return self.basic_accurate_ex(
            image_file=image_file,
            image_file_url=image_file_url,
            options=options,
            scene=scene,
            user_id=user_id,
            message_no=message_no,
        ).as_word_dicts()
