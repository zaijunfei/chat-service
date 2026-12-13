from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework import serializers

from zhizhou_pro.web_api.validators import OssImageUrlField


class OssImageUrlFieldTests(SimpleTestCase):
    def test_accepts_extra_allowed_host(self):
        field = OssImageUrlField()
        url = 'https://oss.kaoyan-vip.cn/wxapp/common/20260901143944mN2i.png'
        self.assertEqual(field.to_internal_value(url), url)

    def test_accepts_oss_http_domain(self):
        with patch(
            'zhizhou_pro.web_api.validators.settings.OSS_HTTP',
            'https://xxyy.oss-cn-hangzhou.aliyuncs.com',
        ):
            field = OssImageUrlField()
            url = 'https://xxyy.oss-cn-hangzhou.aliyuncs.com/wxapp/common/1.png'
            self.assertEqual(field.to_internal_value(url), url)

    def test_rejects_unknown_domain(self):
        field = OssImageUrlField()
        with self.assertRaises(serializers.ValidationError):
            field.to_internal_value('https://evil.example.com/wxapp/common/1.png')

    def test_allows_blank(self):
        field = OssImageUrlField(allow_blank=True)
        self.assertEqual(field.to_internal_value(''), '')