from html import escape as html_escape
from urllib.parse import urlparse

from django.conf import settings
from rest_framework import serializers

from django_ext.base_validator import BaseValidator
from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.models.energy import ZZEnergySceneModeConfig

from zhizhou_pro.models import ZZConversation
from zhizhou_pro.web_api.dto import (
    DayiConversationAddDto,
    DayiChatDto,
    DayiMessageStopDto,
    DayiMessageRetryDto,
)


class SanitizedCharField(serializers.CharField):
    """对用户输入的文本做 HTML 转义，防止存储型 XSS"""

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if value:
            value = html_escape(value)
        return value


class OssImageUrlField(serializers.CharField):
    """图片 URL 字段，校验域名必须是项目配置的 OSS 域名"""

    # 额外允许的图片域名（如 OSS 自定义域名 / CDN 域名）小程序使用的
    EXTRA_ALLOWED_HOSTS = ['oss.kaoyan-vip.cn','oss.kaoyanvip.cn']

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not value:
            return value
        oss_domain = getattr(settings, 'OSS_HTTP', '')
        allowed_hosts = set(self.EXTRA_ALLOWED_HOSTS)
        if oss_domain:
            # OSS_HTTP 可能是 https://xxx.oss-cn-xxx.aliyuncs.com 或纯域名
            oss_parsed = urlparse(oss_domain) if '://' in oss_domain else urlparse(f'https://{oss_domain}')
            allowed_hosts.add(oss_parsed.netloc or oss_parsed.path)
        if not allowed_hosts:
            return value
        try:
            parsed = urlparse(value)
            if (parsed.scheme not in ('http', 'https') or parsed.netloc not in allowed_hosts
                    or parsed.username or parsed.password or parsed.fragment):
                raise serializers.ValidationError('图片地址不合法')
        except serializers.ValidationError:
            raise
        except Exception:
            raise serializers.ValidationError('图片地址格式不正确')
        return value


class DayiConversationAddValidator(BaseValidator):
    conversation_name = serializers.CharField(required=False, allow_blank=True, default='')
    is_guihua_chat = serializers.BooleanField(required=False, default=False)
    scene = serializers.ChoiceField(
        choices=ZZConversation.Scene.choices,
        required=False,
        allow_blank=True,
        default='',
    )
    platform = serializers.ChoiceField(
        choices=ClientPlatform.choices,
        required=False,
        default=ClientPlatform.PC,
    )
    scene_info = serializers.DictField(required=False, allow_null=True, default=None)
    source = serializers.ChoiceField(
        choices=(
            ('yanxiu', '研修中心'),
            ('school_guide', '择校指南'),
        ),
        required=False,
        allow_blank=True,
        default='',
    )
    dto_class = DayiConversationAddDto


class DayiChatValidator(BaseValidator):
    conversation_id = serializers.CharField()
    query_id = serializers.CharField()
    query = SanitizedCharField(required=False, allow_blank=True, allow_null=True)
    query_id = serializers.CharField(required=False, allow_blank=True, allow_null=True, default='')
    query = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    images = serializers.ListField(
        child=OssImageUrlField(required=False, allow_blank=True),
        required=False,
        default=list
    )
    intention = serializers.CharField(required=False, allow_blank=True, allow_null=True, default='')
    mode = serializers.ChoiceField(
        choices=ZZEnergySceneModeConfig.Mode.choices,
        required=False,
        allow_blank=True,
        default='',
    )
    scene_info = serializers.DictField(required=False, allow_null=True, default=None)
    user_history_data = serializers.CharField(
        required=False, allow_blank=True, allow_null=True,
        trim_whitespace=False, default=None,
    )
    is_debug = serializers.BooleanField(required=False, default=False)
    source = serializers.ChoiceField(
        choices=(
            ('yanxiu', '研修中心'),
            ('school_guide', '择校指南'),
        ),
        required=False,
        allow_blank=True,
        default='',
    )
    prepare_id = serializers.CharField(
        required=False, allow_blank=True, default='',
    )
    dto_class = DayiChatDto


class DayiMessageStopValidator(BaseValidator):
    message_id = serializers.CharField()
    dto_class = DayiMessageStopDto


class DayiMessageRetryValidator(BaseValidator):
    message_id = serializers.CharField()
    task_id = serializers.IntegerField(required=False, allow_null=True)
    dto_class = DayiMessageRetryDto
