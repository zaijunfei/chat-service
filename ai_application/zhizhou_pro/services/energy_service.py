import uuid

from decimal import Decimal, ROUND_CEILING
from typing import Optional

from django.db import transaction
from django.db.models import Prefetch, Sum
from django.utils import timezone
from django_ext.exceptions import InternalException

from zhizhou_pro.models import (
    ColearnCourse,
    ZZEnergyConfig,
    ZZEnergyConsumption,
    ZZEnergyConsumptionDetail,
    ZZEnergyBillingStageConfig,
    ZZEnergyDetail,
    ZZEnergyDetailAllocation,
    ZZEnergyModeModelConfig,
    ZZEnergySceneModeConfig,
    ZZEnergyOrder,
    ZZEnergyProduct,
    ZZEnergyRefundApplication,
    ZZEnergyRefundDetail,
    ZZConversation,
    ZZMessage,
    ZZUser,
)
from zhizhou_pro.constants.platform import ClientPlatform


class EnergyService:
    # 兜底：找不到 ColearnCourse 时，scene_resource_code 存 core_course_code
    SCENE_RESOURCE_TYPE_CORE_COURSE = 'core_course'

    @classmethod
    def resolve_core_course_scene_resource(
        cls, core_course_code: str,
    ) -> tuple[str, str]:
        """对齐 408：优先 study_center_maic_course + ColearnCourse.course_no。"""
        code = (core_course_code or '').strip()
        if not code:
            return '', ''
        course = (
            ColearnCourse.objects.filter(
                is_deleted=False,
                core_course_code=code,
            )
            .exclude(course_no='')
            .order_by('-id')
            .first()
        )
        if course and course.course_no:
            return (
                ZZConversation.SceneResourceType.STUDY_CENTER_MAIC_COURSE,
                course.course_no,
            )
        return cls.SCENE_RESOURCE_TYPE_CORE_COURSE, code

    WELCOME_GIFT_PRODUCT_NAME = '新用户见面礼'
    INSUFFICIENT_ENERGY_ERROR_CODE = '50125'
    ENERGY_QUANTUM = Decimal('0.01')
    CONSUMPTION_PRICE_TIER_ORDER = {
        ZZEnergyProduct.PriceTier.FREE: 1,
        ZZEnergyProduct.PriceTier.PROMOTIONAL: 2,
        ZZEnergyProduct.PriceTier.SPECIAL: 3,
        ZZEnergyProduct.PriceTier.DISCOUNT: 4,
        ZZEnergyProduct.PriceTier.REGULAR: 5,
    }

    ACTIVE_REFUND_APPLICATION_STATUSES = {
        ZZEnergyRefundApplication.Status.PENDING_REVIEW,
        ZZEnergyRefundApplication.Status.APPROVED,
        ZZEnergyRefundApplication.Status.REFUNDING,
    }

    # 账单明细 status=refund 对应的订单状态；聚合"退款"筛选
    REFUND_ORDER_STATUSES = (
        ZZEnergyOrder.Status.REFUND_FAILED,
        ZZEnergyOrder.Status.REFUNDING,
        ZZEnergyOrder.Status.PARTIALLY_REFUNDED,
        ZZEnergyOrder.Status.REFUNDED,
    )

    CONSUMPTION_FEATURE_BY_CONFIG_FEATURE = {
        ZZEnergySceneModeConfig.Feature.QA: ZZEnergyConsumption.Feature.QA,
        ZZEnergySceneModeConfig.Feature.WRONG_QUESTION: ZZEnergyConsumption.Feature.WRONG_QUESTION_EXTRACTION,
        ZZEnergySceneModeConfig.Feature.NOTE: ZZEnergyConsumption.Feature.NOTE_EXTRACTION,
        ZZEnergySceneModeConfig.Feature.OPENCLAW_GUIHUA_CHAT: ZZEnergyConsumption.Feature.OPENCLAW_GUIHUA_CHAT,
        ZZEnergySceneModeConfig.Feature.ESSAY_REVIEW: ZZEnergyConsumption.Feature.ESSAY_REVIEW,
        ZZEnergySceneModeConfig.Feature.MATH_PRACTICE_GRADE: (
            ZZEnergyConsumption.Feature.MATH_PRACTICE_GRADE
        ),
        ZZEnergySceneModeConfig.Feature.ENGLISH_LONG_SENTENCE: (
            ZZEnergyConsumption.Feature.ENGLISH_LONG_SENTENCE
        ),
    }

    # 作文相关消费挂靠的 source_type（与 source_id 组成幂等键）
    ESSAY_SOURCE_SUBMISSION = 'essay_submission'
    ESSAY_SOURCE_POLISH_CUSTOM = 'essay_polish_custom'
    ESSAY_SOURCE_CORPUS_ADD = 'essay_corpus_add'
    ESSAY_SOURCE_CORPUS_NOTEBOOK = 'essay_corpus_notebook'

    INTERNAL_CONSUMPTION_FEATURE_BY_SOURCE = {
        'wrong_question_archiving': ZZEnergyConsumption.Feature.WRONG_QUESTION_ARCHIVING,
        'classroom_wq_archiving': ZZEnergyConsumption.Feature.WRONG_QUESTION_ARCHIVING,
        'learning_center_wq_archiving': ZZEnergyConsumption.Feature.WRONG_QUESTION_ARCHIVING,
        'note_archiving': ZZEnergyConsumption.Feature.NOTE_ARCHIVING,
        'similar_question': ZZEnergyConsumption.Feature.SIMILAR_QUESTION,
        'math_practice_report': ZZEnergyConsumption.Feature.MATH_PRACTICE_REPORT,
    }

    INTERNAL_DETAIL_FEATURE_BY_SOURCE_AND_SCENE = {
        ('wrong_question_archiving', 'chapter_identify'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_CHAPTER_IDENTIFICATION,
        ('wrong_question_archiving', 'knowledge_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_KNOWLEDGE_MATCHING,
        ('wrong_question_archiving', 'question_structurize'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_QUESTION_STRUCTURIZATION,
        ('wrong_question_archiving', 'chapter_generation'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_CHAPTER_GENERATION,
        ('classroom_wq_archiving', 'course_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_COURSE_MATCHING,
        ('classroom_wq_archiving', 'chapter_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_CHAPTER_MATCHING,
        ('classroom_wq_archiving', 'knowledge_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_KNOWLEDGE_MATCHING,
        ('classroom_wq_archiving', 'wrong_reason'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_WRONG_REASON_GENERATION,
        ('learning_center_wq_archiving', 'course_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_COURSE_MATCHING,
        ('learning_center_wq_archiving', 'chapter_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_CHAPTER_MATCHING,
        ('learning_center_wq_archiving', 'knowledge_match'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_KNOWLEDGE_MATCHING,
        ('learning_center_wq_archiving', 'wrong_reason'): ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_ARCHIVE_WRONG_REASON_GENERATION,
        ('note_archiving', 'chapter_identify'): ZZEnergyConsumptionDetail.Feature.NOTE_ARCHIVE_CHAPTER_IDENTIFICATION,
        ('note_archiving', 'knowledge_match'): ZZEnergyConsumptionDetail.Feature.NOTE_ARCHIVE_KNOWLEDGE_MATCHING,
        ('note_archiving', 'content_merge'): ZZEnergyConsumptionDetail.Feature.NOTE_ARCHIVE_CONTENT_MERGE,
        ('note_archiving', 'knowledge_relation_parent'): ZZEnergyConsumptionDetail.Feature.NOTE_ARCHIVE_PARENT_KNOWLEDGE_MATCHING,
        ('note_archiving', 'knowledge_relation_child'): ZZEnergyConsumptionDetail.Feature.NOTE_ARCHIVE_CHILD_KNOWLEDGE_MATCHING,
        ('note_archiving', 'chapter_generation'): ZZEnergyConsumptionDetail.Feature.NOTE_ARCHIVE_CHAPTER_GENERATION,
        ('similar_question', 'generate'): ZZEnergyConsumptionDetail.Feature.SIMILAR_QUESTION_GENERATION,
        ('math_practice_report', 'generate'): ZZEnergyConsumptionDetail.Feature.MATH_PRACTICE_REPORT,
    }

    BILLING_SCENE_CODES = frozenset({
        ZZEnergyBillingStageConfig.BillingScene.NORMAL,
        ZZEnergyBillingStageConfig.BillingScene.CLASSROOM,
        ZZEnergyBillingStageConfig.BillingScene.STUDY_CENTER,
        ZZEnergyBillingStageConfig.BillingScene.MP_QA,
        ZZEnergyBillingStageConfig.BillingScene.MP_SHUATI_QA,
        ZZEnergyBillingStageConfig.BillingScene.ESSAY_REVIEW,
        ZZEnergyBillingStageConfig.BillingScene.SCHOOL_GUIDE,
        ZZEnergyBillingStageConfig.BillingScene.BK_SPACE,
    })

    MP_SHUATI_SCENE_SUBTYPE_BY_MODE = {
        'general': ZZEnergyConsumption.SceneSubtype.GENERAL_PRACTICE_REPORT,
        'single_kp': ZZEnergyConsumption.SceneSubtype.KNOWLEDGE_REPORT,
        'chapter_enhance_qa': ZZEnergyConsumption.SceneSubtype.CONSOLIDATION_PRACTICE,
        'general_qa': ZZEnergyConsumption.SceneSubtype.GENERAL_PRACTICE,
        'chapter': ZZEnergyConsumption.SceneSubtype.PRACTICE_REPORT,
        'chapter_qa': ZZEnergyConsumption.SceneSubtype.CHAPTER_PRACTICE,
        'english_qa': ZZEnergyConsumption.SceneSubtype.ENGLISH_PRACTICE,
        # 外刊阅读答疑：与英语真题答疑同一计费子场景（英语练习）
        'english_waikan_qa': ZZEnergyConsumption.SceneSubtype.ENGLISH_PRACTICE,
        'knowledge_block_qa': ZZEnergyConsumption.SceneSubtype.KNOWLEDGE_BLOCK_PRACTICE,
        'knowledge_block_report_qa': ZZEnergyConsumption.SceneSubtype.KNOWLEDGE_BLOCK_PRACTICE_REPORT,
        # 数学单题解析暂复用章节刷问答子场景
        'math_practice_qa': ZZEnergyConsumption.SceneSubtype.CHAPTER_PRACTICE,
        # 数学知识点刷题报告页答疑 → 账单来源「小程序-知识点刷题报告」
        'math_practice_report_qa':
            ZZEnergyConsumption.SceneSubtype.KNOWLEDGE_POINT_PRACTICE_REPORT,
    }

    @classmethod
    def resolve_scene_subtype(cls, conversation) -> str:
        """根据小程序刷题会话的业务上下文生成消费子场景快照。"""
        if conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            return ''
        scene_info = conversation.scene_info
        if not isinstance(scene_info, dict) or scene_info.get('scene') != 'ai_shuati':
            return ''
        shuati_mode = str(scene_info.get('shuati_mode') or '').strip()
        return cls.MP_SHUATI_SCENE_SUBTYPE_BY_MODE.get(shuati_mode, '')

    GUIHUA_SOURCE_SCHOOL_GUIDE = 'school_guide'

    @classmethod
    def guihua_scene_subtype(cls, source: Optional[str]) -> str:
        """考研规划消费来源：择校指南单独记子场景，其余保持研修中心。"""
        if str(source or '').strip() == cls.GUIHUA_SOURCE_SCHOOL_GUIDE:
            return ZZEnergyConsumption.SceneSubtype.SCHOOL_GUIDE
        return ''

    @classmethod
    def guihua_scene_subtype_from_inputs(cls, inputs, conversation=None) -> str:
        """择校指南记在消息 inputs，或会话 scene_info.source。"""
        if isinstance(inputs, dict):
            subtype = cls.guihua_scene_subtype(inputs.get('guihua_source'))
            if subtype:
                return subtype
            scene_info = inputs.get('scene_info')
            if isinstance(scene_info, dict):
                subtype = cls.guihua_scene_subtype(scene_info.get('source'))
                if subtype:
                    return subtype
        scene_info = getattr(conversation, 'scene_info', None) if conversation is not None else None
        if isinstance(scene_info, dict):
            return cls.guihua_scene_subtype(scene_info.get('source'))
        return ''

    @classmethod
    def guihua_scene_subtype_from_message(cls, message) -> str:
        return cls.guihua_scene_subtype_from_inputs(
            getattr(message, 'inputs', None),
            getattr(message, 'conversation', None),
        )

    @classmethod
    def resolve_message_scene_subtype(cls, message) -> str:
        """考研规划来源优先于刷题子场景；择校指南不依赖会话 scene。"""
        guihua_subtype = cls.guihua_scene_subtype_from_message(message)
        if guihua_subtype:
            return guihua_subtype
        if getattr(message.conversation, 'scene', '') == ZZConversation.Scene.OPENCLAW_GUIHUA_CHAT:
            return ''
        return cls.resolve_scene_subtype(message.conversation)

    @classmethod
    def normalize_billing_scene(cls, scene: Optional[str]) -> str:
        """将调用场景归一为计费配置使用的场景编码。"""
        normalized_scene = str(scene or '').strip().lower()
        if normalized_scene in cls.BILLING_SCENE_CODES:
            return normalized_scene
        return ZZEnergyBillingStageConfig.BillingScene.NORMAL

    @classmethod
    def resolve_guihua_billing_scene(cls, message, fallback_scene: str = '') -> str:
        """择校指南考研规划走独立计费场景，研修中心继续用原场景。"""
        if (
            cls.resolve_message_scene_subtype(message)
            == ZZEnergyConsumption.SceneSubtype.SCHOOL_GUIDE
        ):
            return ZZEnergyBillingStageConfig.BillingScene.SCHOOL_GUIDE
        return fallback_scene

    @classmethod
    def normalize_platform(cls, platform: Optional[str]) -> str:
        normalized = str(platform or '').strip().lower()
        if normalized not in ClientPlatform.values:
            raise InternalException(code='50000', detail='客户端平台参数无效')
        return normalized

    @classmethod
    def is_billing_enabled(
        cls, feature_code: str, scene: Optional[str], platform: str,
    ) -> bool:
        """查询消费功能在指定场景是否计入能量值消费。

        配置缺失时保持现有行为，默认计费，避免漏配导致模型调用免费。
        """
        billing_scene = cls.normalize_billing_scene(scene)
        platform = cls.normalize_platform(platform)
        is_enabled = ZZEnergyBillingStageConfig.objects.filter(
            feature_code=feature_code,
            billing_scene=billing_scene,
            platform=platform,
            is_deleted=False,
        ).values_list('is_enabled', flat=True).first()
        return True if is_enabled is None else is_enabled

    @classmethod
    def resolve_consumption_feature(
        cls, config_feature_code: str, consumption_feature_code: Optional[str] = None,
    ) -> str:
        if consumption_feature_code:
            return consumption_feature_code
        feature_code = cls.CONSUMPTION_FEATURE_BY_CONFIG_FEATURE.get(config_feature_code)
        if feature_code:
            return feature_code
        raise InternalException(code='50000', detail='消费功能分类未配置')

    @classmethod
    def normalize_mode(cls, feature_code: str, mode: Optional[str]) -> str:
        normalized = str(mode or '').strip().lower()
        if feature_code == ZZEnergySceneModeConfig.Feature.INTERNAL:
            # 内部调用不绑定固定模式，统一使用后台为 internal 场景配置的默认模式。
            return ''
        return normalized

    @classmethod
    def get_config(cls, feature_code: str, mode: Optional[str]):
        normalized_mode = cls.normalize_mode(feature_code, mode)
        scene_mode_queryset = ZZEnergySceneModeConfig.objects.filter(
            is_deleted=False,
            is_enabled=True,
            feature_code=feature_code,
        )
        if normalized_mode:
            scene_mode = scene_mode_queryset.filter(mode=normalized_mode).first()
        else:
            scene_mode = scene_mode_queryset.filter(is_default=True).order_by('id').first()
        if not scene_mode:
            detail = '当前模式服务未配置' if normalized_mode else '当前场景默认模式未配置'
            raise InternalException(code='50000', detail=detail)
        normalized_mode = scene_mode.mode
        config = ZZEnergyModeModelConfig.objects.filter(
            is_deleted=False,
            is_enabled=True,
            mode=normalized_mode,
        ).order_by('id').first()
        if not config:
            raise InternalException(code='50000', detail='当前模式模型未配置')
        if config.token_multiplier <= 0:
            raise InternalException(code='50000', detail='能量值换算配置无效')
        return config

    @classmethod
    def get_internal_model_config(cls) -> ZZEnergyModeModelConfig:
        """获取内部任务统一使用的默认模型配置。"""
        return cls.get_config(ZZEnergySceneModeConfig.Feature.INTERNAL, None)

    @staticmethod
    def resolve_model_provider(model_provider: str, mode_model_config) -> str:
        """优先使用实际调用结果，缺失时使用模式模型配置中的提供方。"""
        return str(model_provider or '').strip() or mode_model_config.model_provider

    @staticmethod
    def get_config_value(config_key: str) -> str:
        config_value = ZZEnergyConfig.objects.filter(
            config_key=config_key,
            is_deleted=False,
            is_enabled=True,
        ).values_list('config_value', flat=True).first()
        if config_value is None:
            raise InternalException(
                code='50000', detail=f'能量值配置未设置: {config_key}'
            )
        return config_value

    @classmethod
    def get_tokens_per_energy(cls) -> int:
        try:
            tokens_per_energy = int(
                cls.get_config_value(ZZEnergyConfig.Key.TOKENS_PER_ENERGY)
            )
        except (TypeError, ValueError):
            raise InternalException(code='50000', detail='能量值兑换配置无效')
        if tokens_per_energy <= 0:
            raise InternalException(code='50000', detail='能量值兑换配置无效')
        return tokens_per_energy

    @classmethod
    def get_energy_quantum(cls) -> Decimal:
        try:
            energy_quantum = Decimal(
                cls.get_config_value(ZZEnergyConfig.Key.ENERGY_QUANTUM)
            )
        except (TypeError, ValueError, ArithmeticError):
            raise InternalException(code='50000', detail='能量值最小精度配置无效')
        if (
            not energy_quantum.is_finite()
            or energy_quantum != cls.ENERGY_QUANTUM
        ):
            raise InternalException(code='50000', detail='能量值最小精度配置无效')
        return cls.ENERGY_QUANTUM

    @staticmethod
    def get_balance(user: ZZUser) -> Decimal:
        if not ZZUser.objects.filter(pk=user.pk, is_deleted=False).exists():
            raise InternalException(code='41001', detail='用户不存在')
        balance = ZZEnergyDetail.objects.filter(
            user=user,
            detail_type__in=(
                ZZEnergyDetail.Type.RECHARGE,
                ZZEnergyDetail.Type.GIFT,
            ),
            is_deleted=False,
        ).aggregate(total=Sum('package_remaining_energy'))['total']
        return balance if balance is not None else Decimal('0.00')

    @classmethod
    def is_refund_detail_frozen(cls, refund_detail) -> bool:
        application_status = refund_detail.refund_application.status
        if application_status in {
            ZZEnergyRefundApplication.Status.PENDING_REVIEW,
            ZZEnergyRefundApplication.Status.APPROVED,
        }:
            return True
        if application_status != ZZEnergyRefundApplication.Status.REFUNDING:
            return False
        refund_order = refund_detail.refund_order
        return (
            refund_order is None
            or refund_order.status == refund_order.Status.PROCESSING
        )

    @classmethod
    def get_source_lots(cls, user: ZZUser) -> list[dict]:
        allocation_prefetch = Prefetch(
            'energy_detail_allocations',
            queryset=ZZEnergyDetailAllocation.objects.filter(
                is_deleted=False
            ),
            to_attr='active_usage_allocations',
        )
        refund_detail_prefetch = Prefetch(
            'refund_details',
            queryset=ZZEnergyRefundDetail.objects.filter(
                is_deleted=False,
                refund_application__is_deleted=False,
            ).select_related('refund_application', 'refund_order'),
            to_attr='active_refund_details',
        )
        source_details = ZZEnergyDetail.objects.filter(
            user=user,
            detail_type__in=(
                ZZEnergyDetail.Type.RECHARGE,
                ZZEnergyDetail.Type.GIFT,
            ),
            is_deleted=False,
        ).select_related('recharge_order').prefetch_related(
            allocation_prefetch,
            refund_detail_prefetch,
        ).order_by('add_time', 'id')

        lots = []
        for source_detail in source_details:
            if source_detail.changing_energy <= 0:
                raise InternalException(
                    code='50000', detail='来源能量值明细数据异常'
                )
            package_remaining_energy = max(
                Decimal('0.00'),
                source_detail.package_remaining_energy or Decimal('0.00'),
            )
            frozen_energy = min(
                package_remaining_energy,
                sum(
                    (
                        refund_detail.frozen_energy
                        for refund_detail in source_detail.active_refund_details
                        if cls.is_refund_detail_frozen(refund_detail)
                    ),
                    Decimal('0.00'),
                ),
            )
            lots.append({
                'source_detail': source_detail,
                'source_type': source_detail.detail_type,
                'order': getattr(source_detail, 'recharge_order', None),
                'credited_energy': source_detail.changing_energy,
                'remaining_energy': package_remaining_energy,
                'frozen_energy': frozen_energy,
                'available_energy': max(
                    Decimal('0.00'), package_remaining_energy - frozen_energy
                ),
            })
        return lots

    @classmethod
    def get_balance_summary(cls, user: ZZUser) -> dict:
        lots = cls.get_source_lots(user)
        breakdown = {
            'purchased_energy': {
                'total': Decimal('0.00'),
                'available': Decimal('0.00'),
                'frozen': Decimal('0.00'),
            },
            'gift_energy': {
                'total': Decimal('0.00'),
                'available': Decimal('0.00'),
                'frozen': Decimal('0.00'),
            },
        }
        for lot in lots:
            group_key = (
                'purchased_energy'
                if lot['source_type'] == ZZEnergyDetail.Type.RECHARGE
                else 'gift_energy'
            )
            group = breakdown[group_key]
            # 仅统计仍有余额的来源；部分消费的套餐仍保留其原始发放量。
            if lot['remaining_energy'] > 0:
                group['total'] += lot['credited_energy']
            group['available'] += lot['available_energy']
            group['frozen'] += lot['frozen_energy']
        # 总计为仍有余额的来源的原始发放量。已用完或退款成功而余额
        # 归零的来源不计入；退款中的来源仍保留在总计中。
        total_energy = sum(
            (
                lot['credited_energy']
                for lot in lots
                if lot['remaining_energy'] > 0
            ),
            Decimal('0.00'),
        )
        frozen_energy = sum(
            (lot['frozen_energy'] for lot in lots), Decimal('0.00')
        )
        available_energy = sum(
            (lot['available_energy'] for lot in lots), Decimal('0.00')
        )
        return {
            'total_energy': total_energy,
            'frozen_energy': frozen_energy,
            'available_energy': available_energy,
            'breakdown': breakdown,
        }

    @classmethod
    def get_available_balance(cls, user: ZZUser) -> Decimal:
        return cls.get_balance_summary(user)['available_energy']

    @classmethod
    def ensure_available(
        cls,
        user: ZZUser,
        platform: str,
        feature_code: Optional[str] = None,
        scene: Optional[str] = None,
    ) -> None:
        """校验用户余额；未计费的功能场景不应因余额不足被拦截。"""
        if feature_code and not cls.is_billing_enabled(feature_code, scene, platform):
            return
        if cls.get_available_balance(user) <= 0:
            raise InternalException(
                code=cls.INSUFFICIENT_ENERGY_ERROR_CODE,
                detail='能量值不足，请先充值',
            )

    @staticmethod
    def calculate_standard_tokens(config, input_tokens: int, output_tokens: int) -> int:
        total_tokens = max(0, input_tokens) + max(0, output_tokens)
        value = Decimal(total_tokens) * config.token_multiplier
        return int(value.to_integral_value(rounding=ROUND_CEILING))

    @classmethod
    def calculate_energy(cls, standard_tokens: int, tokens_per_energy: int) -> Decimal:
        if standard_tokens <= 0:
            return Decimal('0.00')
        return (
            Decimal(standard_tokens) / Decimal(tokens_per_energy)
        ).quantize(cls.get_energy_quantum(), rounding=ROUND_CEILING)

    @staticmethod
    def calculate_actual_energy(
        balance: Decimal, expected_energy: Decimal
    ) -> Decimal:
        return min(
            max(Decimal('0.00'), balance),
            max(Decimal('0.00'), expected_energy),
        )

    @staticmethod
    def sync_source_package_remaining_energy(
        source_detail: ZZEnergyDetail,
    ) -> None:
        allocated_energy = sum(
            (
                abs(value)
                for value in ZZEnergyDetailAllocation.objects.filter(
                    source_energy_detail=source_detail,
                    is_deleted=False,
                ).values_list('changing_energy', flat=True)
            ),
            Decimal('0.00'),
        )
        source_detail.package_remaining_energy = max(
            Decimal('0.00'), source_detail.changing_energy - allocated_energy,
        )
        source_detail.save(update_fields=[
            'package_remaining_energy', 'modified_time',
        ])

    # 保留旧方法名，避免已有业务调用在发布过渡期中中断。
    sync_source_remaining_energy = sync_source_package_remaining_energy

    @staticmethod
    def order_consumption_lots(lots: list[dict]) -> list[dict]:
        return sorted(
            lots,
            key=lambda lot: (
                # 原逻辑：先按价格等级区分，再按入账时间和来源明细 ID。
                # EnergyService.CONSUMPTION_PRICE_TIER_ORDER.get(
                #     (
                #         ZZEnergyProduct.PriceTier.FREE
                #         if lot['source_type'] == ZZEnergyDetail.Type.GIFT
                #         else getattr(lot.get('order'), 'price_tier', '')
                #     ),
                #     len(EnergyService.CONSUMPTION_PRICE_TIER_ORDER) + 1,
                # ),
                0 if (
                    lot['source_type'] == ZZEnergyDetail.Type.GIFT
                    or getattr(lot.get('order'), 'price_tier', '')
                    == ZZEnergyProduct.PriceTier.FREE
                ) else 1,
                lot['source_detail'].add_time,
                lot['source_detail'].id,
            ),
        )

    @classmethod
    def calculate_consumption_amount(
        cls, lots: list[dict], actual_energy: Decimal,
    ) -> Decimal:
        """按本次消耗的来源能量折算实际消费金额（元）。"""
        remaining = actual_energy
        amount = Decimal('0.000000')
        for lot in cls.order_consumption_lots(lots):
            allocated = min(lot['available_energy'], remaining)
            if allocated <= 0:
                continue
            order = lot['order']
            if (
                lot['source_type'] == ZZEnergyDetail.Type.RECHARGE
                and order is not None
            ):
                purchased_energy = (
                    order.base_energy_amount * order.purchase_quantity
                )
                if purchased_energy > 0:
                    amount += (
                        allocated * Decimal(order.paid_amount_fen)
                        / Decimal('100') / purchased_energy
                    )
            remaining -= allocated
            if remaining <= 0:
                break
        if remaining > 0:
            raise InternalException(
                code='50000', detail='消费能量值无法匹配来源明细'
            )
        return amount.quantize(Decimal('0.000001'))

    @classmethod
    def allocate_consumption(
        cls,
        energy_detail: ZZEnergyDetail,
        lots: list[dict],
        actual_energy: Decimal,
    ) -> None:
        remaining = actual_energy
        allocations = []
        ordered_lots = cls.order_consumption_lots(lots)
        for lot in ordered_lots:
            allocated = min(lot['available_energy'], remaining)
            if allocated <= 0:
                continue
            allocations.append(ZZEnergyDetailAllocation(
                energy_detail=energy_detail,
                source_energy_detail=lot['source_detail'],
                changing_energy=allocated,
            ))
            remaining -= allocated
            if remaining <= 0:
                break
        if remaining > 0:
            raise InternalException(
                code='50000', detail='消费能量值无法匹配来源明细'
            )
        ZZEnergyDetailAllocation.objects.bulk_create(allocations)
        source_details = {}
        for allocation in allocations:
            source_details[allocation.source_energy_detail_id] = (
                allocation.source_energy_detail
            )
        for source_detail in source_details.values():
            cls.sync_source_package_remaining_energy(source_detail)

    @classmethod
    def create_consumption_energy_detail(
        cls,
        *,
        user,
        consumption: ZZEnergyConsumption,
        actual_energy: Decimal,
        remaining_energy: Decimal,
        remark: str,
        idempotency_key: str,
        lots: list[dict],
    ) -> ZZEnergyDetail:
        """写入消费流水；免计费消费也保留零变动流水供账单展示。"""
        energy_detail = ZZEnergyDetail.objects.create(
            user=user,
            detail_type=ZZEnergyDetail.Type.CONSUMPTION,
            changing_energy=actual_energy,
            remaining_energy=remaining_energy,
            consumption=consumption,
            remark=remark,
            idempotency_key=idempotency_key,
        )
        if actual_energy > 0:
            cls.allocate_consumption(energy_detail, lots, actual_energy)
        return energy_detail

    @staticmethod
    def resolve_internal_task_scene_resource(agent_task) -> tuple[str, str]:
        """解析内部归档任务关联的学习资源，供消费账单展示。"""
        source_type = agent_task.source_type

        if source_type == 'math_practice_report':
            from zhizhou_pro.models import ZZDPRound

            try:
                round_id = int(agent_task.source_id)
            except (TypeError, ValueError):
                return '', ''
            round_obj = ZZDPRound.objects.filter(
                id=round_id, is_deleted=False,
            ).first()
            return EnergyService.resolve_core_course_scene_resource(
                getattr(round_obj, 'core_course_code', None) or '',
            )

        try:
            practice_answer_id = int(agent_task.source_id)
        except (TypeError, ValueError):
            return '', ''

        if source_type == 'classroom_wq_archiving':
            from zhizhou_pro.models.course_question_bank import (
                ZZCourseDocumentQuestionPracticeAnswer,
            )

            answer = (
                ZZCourseDocumentQuestionPracticeAnswer.objects.filter(
                    id=practice_answer_id, is_deleted=False,
                ).select_related('question__document').first()
            )
            document = answer.question.document if answer and answer.question else None
            return ('course', document.document_no) if document else ('', '')

        if source_type == 'learning_center_wq_archiving':
            from zhizhou_pro.models.study_center import ZZSCQuestionPracticeAnswer

            task_resource_code = (
                (agent_task.file_objs or {}).get('scene_resource_code', '')
                if isinstance(agent_task.file_objs, dict) else ''
            )
            if (
                isinstance(task_resource_code, str)
                and task_resource_code.startswith('qgs-')
                and task_resource_code.removeprefix('qgs-').isdigit()
            ):
                return 'video', task_resource_code

            answer = (
                ZZSCQuestionPracticeAnswer.objects.filter(
                    id=practice_answer_id, is_deleted=False,
                ).select_related(
                    'practice__video__record',
                    'practice__knowledge__textbook__subject',
                ).first()
            )
            practice = answer.practice if answer else None
            knowledge = practice.knowledge if practice else None
            textbook = knowledge.textbook if knowledge else None
            if textbook:
                return 'video', f'qgs-{textbook.id}'
            video = practice.video if practice else None
            record = video.record if video else None
            return ('video', record.video_no) if record else ('', '')

        return '', ''

    @classmethod
    def charge_internal_result(
        cls, *, agent_task, llm_result, scene: str, source: str, detail_scene: str,
        platform: str,
    ):
        consumption_feature_code = cls.INTERNAL_CONSUMPTION_FEATURE_BY_SOURCE.get(source)
        detail_feature_code = cls.INTERNAL_DETAIL_FEATURE_BY_SOURCE_AND_SCENE.get(
            (source, detail_scene)
        )
        if not consumption_feature_code or not detail_feature_code:
            raise InternalException(code='50000', detail='内部消费步骤未配置')
        config = cls.get_config(
            ZZEnergySceneModeConfig.Feature.INTERNAL, None,
        )
        scene_resource_type, scene_resource_code = (
            cls.resolve_internal_task_scene_resource(agent_task)
        )
        consumption, _ = ZZEnergyConsumption.objects.get_or_create(
            user=agent_task.user,
            consumption_type=ZZEnergyConsumption.Type.MODEL,
            feature_code=consumption_feature_code,
            source_type=source,
            source_id=str(agent_task.id),
            is_deleted=False,
            defaults={
                'status': ZZEnergyConsumption.Status.PENDING,
                'scene': scene,
                'platform': cls.normalize_platform(platform),
                'scene_resource_type': scene_resource_type,
                'scene_resource_code': scene_resource_code,
                'mode': config.mode,
                'model_provider': '',
                'model_id': '',
            },
        )
        if consumption.status != ZZEnergyConsumption.Status.PENDING:
            return consumption

        input_tokens = max(0, llm_result.usage.prompt_tokens)
        output_tokens = max(0, llm_result.usage.completion_tokens)
        ZZEnergyConsumptionDetail.objects.create(
            consumption=consumption,
            feature_code=detail_feature_code,
            mode=config.mode,
            model_provider=llm_result.model_provider or '',
            model_id=llm_result.model or '',
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            standard_tokens=cls.calculate_standard_tokens(
                config, input_tokens, output_tokens,
            ),
        )
        return consumption

    @classmethod
    def start_message_consumption(
        cls, *, message, feature_code: str, llm_result=None,
    ) -> ZZEnergyConsumption:
        """记录意图识别，并为同一消息的后续业务步骤创建待完成消费。"""
        config = cls.get_config(
            ZZEnergySceneModeConfig.Feature.INTERNAL, None,
        )
        scene_subtype = cls.resolve_message_scene_subtype(message)
        consumption, created = ZZEnergyConsumption.objects.get_or_create(
            user=message.user,
            consumption_type=ZZEnergyConsumption.Type.MODEL,
            feature_code=feature_code,
            source_type='message',
            source_id=message.message_no,
            is_deleted=False,
            defaults={
                'status': ZZEnergyConsumption.Status.PENDING,
                'scene': message.conversation.scene or message.scene or '',
                'scene_subtype': scene_subtype,
                'platform': message.conversation.platform,
                'scene_resource_type': message.conversation.scene_resource_type,
                'scene_resource_code': message.conversation.scene_resource_code,
                'mode': message.mode or config.mode,
                'model_provider': '',
                'model_id': '',
            },
        )
        if (
            not created
            and scene_subtype
            and not consumption.scene_subtype
            and consumption.status == ZZEnergyConsumption.Status.PENDING
        ):
            consumption.scene_subtype = scene_subtype
            consumption.save(update_fields=['scene_subtype', 'modified_time'])
        if llm_result and consumption.status == ZZEnergyConsumption.Status.PENDING:
            cls._append_consumption_detail(
                consumption, config,
                ZZEnergyConsumptionDetail.Feature.INTENT_IDENTIFICATION,
                llm_result,
            )
        return consumption

    @classmethod
    def append_pending_consumption_step(
        cls,
        *,
        consumption: ZZEnergyConsumption | None,
        detail_feature_code: str,
        llm_result,
        platform: str = '',
        fallback_config_feature_code: str,
        fallback_mode: Optional[str],
    ) -> None:
        """按调用开始时的模式计费，明细仍记录实际调用模型。"""
        if not consumption or consumption.status != ZZEnergyConsumption.Status.PENDING:
            return
        config = cls.get_config(
            fallback_config_feature_code, fallback_mode,
        )
        cls._append_consumption_detail(
            consumption, config, detail_feature_code, llm_result,
        )

    @classmethod
    def append_message_consumption_step(
        cls, *, message, detail_feature_code: str, llm_result,
        config_feature_code: str, mode: Optional[str],
    ) -> ZZEnergyConsumption | None:
        consumption = ZZEnergyConsumption.objects.filter(
            user=message.user,
            source_type='message',
            source_id=message.message_no,
            status=ZZEnergyConsumption.Status.PENDING,
            is_deleted=False,
        ).first()
        if consumption is None:
            return None
        config = cls.get_config(config_feature_code, mode)
        cls._append_consumption_detail(
            consumption, config, detail_feature_code, llm_result,
        )
        return consumption

    @classmethod
    def append_task_consumption_step(
        cls,
        *,
        agent_task,
        consumption_feature_code: str,
        detail_feature_code: str,
        llm_result,
        platform: str,
    ) -> ZZEnergyConsumption:
        """记录多步骤异步任务的一次实际模型调用，暂不扣能量。"""
        config = cls.get_config(
            ZZEnergySceneModeConfig.Feature.INTERNAL, None,
        )
        scene_subtype = ''
        source_id = str(getattr(agent_task, 'source_id', '') or '')
        if getattr(agent_task, 'source_type', '') == 'conversation' and source_id:
            inputs = ZZMessage.objects.filter(
                message_no=source_id,
                is_deleted=False,
            ).values_list('inputs', flat=True).first()
            scene_subtype = cls.guihua_scene_subtype_from_inputs(inputs)
        consumption, _ = ZZEnergyConsumption.objects.get_or_create(
            user=agent_task.user,
            consumption_type=ZZEnergyConsumption.Type.MODEL,
            feature_code=consumption_feature_code,
            source_type='agent_task',
            source_id=str(agent_task.id),
            is_deleted=False,
            defaults={
                'status': ZZEnergyConsumption.Status.PENDING,
                'scene': 'openclaw_guihua_chat',
                'scene_subtype': scene_subtype,
                'platform': cls.normalize_platform(platform),
                'mode': config.mode,
                'model_provider': '',
                'model_id': '',
            },
        )
        if consumption.status == ZZEnergyConsumption.Status.PENDING:
            cls._append_consumption_detail(
                consumption, config, detail_feature_code, llm_result,
            )
        return consumption

    @staticmethod
    def _append_consumption_detail(consumption, config, feature_code, llm_result):
        input_tokens = max(0, llm_result.usage.prompt_tokens)
        output_tokens = max(0, llm_result.usage.completion_tokens)
        ZZEnergyConsumptionDetail.objects.create(
            consumption=consumption,
            feature_code=feature_code,
            mode=config.mode,
            model_provider=EnergyService.resolve_model_provider(
                llm_result.model_provider, config,
            ),
            model_id=str(llm_result.model or config.model_id),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            standard_tokens=EnergyService.calculate_standard_tokens(
                config, input_tokens, output_tokens,
            ),
        )

    @classmethod
    def complete_internal_consumption(cls, agent_task) -> ZZEnergyConsumption | None:
        """汇总已记录的调用子表；仅全部业务步骤成功后实际扣能量。"""
        return cls.complete_pending_consumption(
            user=agent_task.user,
            source_type=agent_task.source_type,
            source_id=str(agent_task.id),
        )

    @classmethod
    def complete_message_consumption(cls, message) -> ZZEnergyConsumption | None:
        return cls.complete_pending_consumption(
            user=message.user, source_type='message', source_id=message.message_no,
        )

    @classmethod
    def complete_task_consumption(cls, agent_task) -> ZZEnergyConsumption | None:
        return cls.complete_pending_consumption(
            user=agent_task.user,
            source_type='agent_task',
            source_id=str(agent_task.id),
        )

    @classmethod
    def complete_pending_consumption(
        cls, *, user, source_type: str, source_id: str,
    ) -> ZZEnergyConsumption | None:
        with transaction.atomic():
            consumption = ZZEnergyConsumption.objects.select_for_update().filter(
                user=user, source_type=source_type, source_id=source_id,
                status=ZZEnergyConsumption.Status.PENDING, is_deleted=False,
            ).first()
            if consumption is None:
                return None
            totals = consumption.consumption_details.aggregate(
                input_tokens=Sum('input_tokens'),
                output_tokens=Sum('output_tokens'),
                standard_tokens=Sum('standard_tokens'),
            )
            input_tokens = totals['input_tokens'] or 0
            output_tokens = totals['output_tokens'] or 0
            standard_tokens = totals['standard_tokens'] or 0
            # 总表代表其自身功能（如笔记/错题提取），不能因后置的
            # 章节、知识点预制匹配步骤覆盖模型信息。
            primary_detail = consumption.consumption_details.filter(
                feature_code=consumption.feature_code,
            ).order_by('-id').first()
            # 兼容缺少同功能子表的历史记录。
            if primary_detail is None:
                primary_detail = consumption.consumption_details.order_by('-id').first()
            locked_user = ZZUser.objects.select_for_update().get(pk=user.pk)
            lots = cls.get_source_lots(locked_user)
            available_before = sum(
                (lot['available_energy'] for lot in lots), Decimal('0.00')
            )
            before = available_before
            billing_enabled = cls.is_billing_enabled(
                consumption.feature_code, consumption.scene, consumption.platform,
            )
            # ``expected_energy`` reflects the price converted from the model
            # usage, irrespective of whether this feature is currently billed.
            # A disabled billing switch only waives the actual deduction.
            expected_energy = cls.calculate_energy(
                standard_tokens, cls.get_tokens_per_energy(),
            )
            actual_energy = (
                cls.calculate_actual_energy(available_before, expected_energy)
                if billing_enabled else Decimal('0.00')
            )
            consumption_amount = cls.calculate_consumption_amount(lots, actual_energy)
            consumption.input_tokens = input_tokens
            consumption.output_tokens = output_tokens
            consumption.total_tokens = input_tokens + output_tokens
            consumption.standard_tokens = standard_tokens
            consumption.expected_energy = expected_energy
            consumption.actual_energy = actual_energy
            consumption.energy_balance_before = before
            consumption.energy_balance_after = before - actual_energy
            consumption.consumption_amount = consumption_amount
            if primary_detail:
                consumption.mode = primary_detail.mode
                consumption.model_provider = primary_detail.model_provider
                consumption.model_id = primary_detail.model_id
            consumption.status = ZZEnergyConsumption.Status.COMPLETED
            consumption.save()
            cls.create_consumption_energy_detail(
                user=locked_user,
                consumption=consumption,
                actual_energy=actual_energy,
                remaining_energy=available_before - actual_energy,
                remark='AI功能消耗',
                idempotency_key=f'consumption:{consumption.id}:completed',
                lots=lots,
            )
            return consumption

    @staticmethod
    def fail_internal_consumption(agent_task) -> None:
        ZZEnergyConsumption.objects.filter(
            user=agent_task.user,
            source_type=agent_task.source_type,
            source_id=str(agent_task.id),
            status=ZZEnergyConsumption.Status.PENDING,
            is_deleted=False,
        ).update(status=ZZEnergyConsumption.Status.FAILED, modified_time=timezone.now())

    @staticmethod
    def fail_message_consumption(message) -> None:
        ZZEnergyConsumption.objects.filter(
            user=message.user,
            source_type='message',
            source_id=message.message_no,
            status=ZZEnergyConsumption.Status.PENDING,
            is_deleted=False,
        ).update(status=ZZEnergyConsumption.Status.FAILED, modified_time=timezone.now())

    @staticmethod
    def fail_task_consumption(agent_task) -> None:
        ZZEnergyConsumption.objects.filter(
            user=agent_task.user,
            source_type='agent_task',
            source_id=str(agent_task.id),
            status=ZZEnergyConsumption.Status.PENDING,
            is_deleted=False,
        ).update(status=ZZEnergyConsumption.Status.FAILED, modified_time=timezone.now())

    @staticmethod
    def discard_task_consumption(agent_task) -> None:
        """软删除未满足计费条件的异步任务消费及其调用明细。"""
        now = timezone.now()
        consumptions = ZZEnergyConsumption.objects.filter(
            user=agent_task.user,
            source_type='agent_task',
            source_id=str(agent_task.id),
            status=ZZEnergyConsumption.Status.PENDING,
            is_deleted=False,
        )
        ZZEnergyConsumptionDetail.objects.filter(
            consumption__in=consumptions,
            is_deleted=False,
        ).update(is_deleted=True, modified_time=now)
        consumptions.update(is_deleted=True, modified_time=now)

    @classmethod
    def charge_model(
        cls,
        *,
        user: ZZUser,
        feature_code: str,
        mode: Optional[str],
        model_provider: str,
        model_id: str,
        input_tokens: int,
        output_tokens: int,
        platform: str,
        scene: str = '',
        billing_scene: str = '',
        source_type: str = '',
        source_id: str = '',
        scene_subtype: str = '',
        idempotency_key: Optional[str] = None,
        consumption_feature_code: Optional[str] = None,
        billing_feature_code: Optional[str] = None,
        detail_feature_code: Optional[str] = None,
        aggregate_by_source: bool = False,
        record_mode: Optional[str] = None,
        scene_resource_type: str = '',
        scene_resource_code: str = '',
    ) -> ZZEnergyConsumption | None:
        # 对外 OpenClaw API 用户不进入任何消费记录或扣费流程。
        if user.from_type == 'openclaw_open_api':
            return None

        if idempotency_key:
            existing = ZZEnergyConsumption.objects.filter(
                user=user, idempotency_key=idempotency_key,
            ).first()
            if existing:
                return existing

        config = cls.get_config(feature_code, mode)
        model_provider = cls.resolve_model_provider(model_provider, config)
        standard_tokens = cls.calculate_standard_tokens(
            config, input_tokens, output_tokens,
        )
        expected = cls.calculate_energy(
            standard_tokens, cls.get_tokens_per_energy(),
        )
        return cls._create_consumption(
            user=user,
            consumption_type=ZZEnergyConsumption.Type.MODEL,
            feature_code=cls.resolve_consumption_feature(
                feature_code, consumption_feature_code,
            ),
            detail_feature_code=detail_feature_code,
            billing_feature_code=billing_feature_code,
            aggregate_by_source=aggregate_by_source,
            scene=scene,
            billing_scene=billing_scene,
            platform=platform,
            mode=record_mode if record_mode is not None else config.mode,
            model_provider=model_provider,
            model_id=model_id or '',
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            standard_tokens=standard_tokens,
            expected_energy=expected,
            source_type=source_type,
            source_id=source_id,
            scene_subtype=scene_subtype,
            idempotency_key=idempotency_key,
            scene_resource_type=scene_resource_type,
            scene_resource_code=scene_resource_code,
        )

    @classmethod
    def _create_consumption(
        cls,
        *,
        user,
        consumption_type,
        feature_code,
        detail_feature_code,
        billing_feature_code,
        aggregate_by_source,
        scene,
        platform,
        mode,
        model_provider,
        model_id,
        input_tokens,
        output_tokens,
        standard_tokens,
        expected_energy,
        source_type,
        source_id,
        idempotency_key,
        scene_subtype='',
        billing_scene='',
        openmaic_knowledge_course=None,
        require_full_balance=False,
        scene_resource_type='',
        scene_resource_code='',
    ):
        with transaction.atomic():
            locked_user = ZZUser.objects.select_for_update().get(pk=user.pk)
            return cls._create_consumption_for_locked_user(
                user=locked_user,
                consumption_type=consumption_type,
                feature_code=feature_code,
                detail_feature_code=detail_feature_code,
                billing_feature_code=billing_feature_code,
                aggregate_by_source=aggregate_by_source,
                scene=scene,
                billing_scene=billing_scene,
                platform=platform,
                mode=mode,
                model_provider=model_provider,
                model_id=model_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                standard_tokens=standard_tokens,
                expected_energy=expected_energy,
                source_type=source_type,
                source_id=source_id,
                idempotency_key=idempotency_key,
                scene_subtype=scene_subtype,
                openmaic_knowledge_course=openmaic_knowledge_course,
                require_full_balance=require_full_balance,
                scene_resource_type=scene_resource_type,
                scene_resource_code=scene_resource_code,
            )

    @classmethod
    def _create_consumption_for_locked_user(
        cls,
        *,
        user,
        consumption_type,
        feature_code,
        detail_feature_code,
        billing_feature_code=None,
        aggregate_by_source,
        scene,
        platform,
        mode,
        model_provider,
        model_id,
        input_tokens,
        output_tokens,
        standard_tokens,
        expected_energy,
        source_type,
        source_id,
        idempotency_key,
        scene_subtype='',
        billing_scene='',
        openmaic_knowledge_course=None,
        require_full_balance=False,
        scene_resource_type='',
        scene_resource_code='',
    ):
        if idempotency_key:
            existing = ZZEnergyConsumption.objects.filter(
                user=user,
                idempotency_key=idempotency_key,
            ).first()
            if existing:
                return existing
        platform = cls.normalize_platform(platform)
        billing_enabled = cls.is_billing_enabled(
            billing_feature_code or feature_code, billing_scene or scene, platform,
        )
        lots = cls.get_source_lots(user)
        before = sum(
            (lot['available_energy'] for lot in lots), Decimal('0.00')
        )
        tracked_balance = sum(
            (lot['remaining_energy'] for lot in lots), Decimal('0.00')
        )
        package_balance = cls.get_balance(user)
        if tracked_balance != package_balance:
            raise InternalException(
                code='50000', detail='能量值余额与来源明细不一致'
            )
        available_balance = sum(
            (lot['available_energy'] for lot in lots), Decimal('0.00')
        )
        actual_energy = (
            cls.calculate_actual_energy(available_balance, expected_energy)
            if billing_enabled else Decimal('0.00')
        )
        if billing_enabled and require_full_balance and actual_energy < expected_energy:
            raise InternalException(
                code=cls.INSUFFICIENT_ENERGY_ERROR_CODE,
                detail='能量值不足，请先充值',
            )
        after = before - actual_energy
        consumption_amount = cls.calculate_consumption_amount(
            lots, actual_energy,
        )
        consumption = None
        if aggregate_by_source:
            consumption = ZZEnergyConsumption.objects.select_for_update().filter(
                user=user,
                consumption_type=consumption_type,
                feature_code=feature_code,
                source_type=source_type,
                source_id=source_id,
                is_deleted=False,
            ).order_by('-id').first()
        if consumption is None:
            consumption = ZZEnergyConsumption.objects.create(
                user=user,
                consumption_type=consumption_type,
                feature_code=feature_code,
                scene=scene,
                scene_resource_type=scene_resource_type,
                scene_resource_code=scene_resource_code,
                platform=platform,
                mode=mode,
                model_provider=model_provider,
                model_id=model_id,
                input_tokens=max(0, input_tokens),
                output_tokens=max(0, output_tokens),
                total_tokens=max(0, input_tokens) + max(0, output_tokens),
                standard_tokens=standard_tokens,
                expected_energy=expected_energy,
                actual_energy=actual_energy,
                energy_balance_before=before,
                energy_balance_after=after,
                consumption_amount=consumption_amount,
                source_type=source_type,
                source_id=source_id,
                scene_subtype=scene_subtype or '',
                openmaic_knowledge_course=openmaic_knowledge_course,
                idempotency_key=idempotency_key,
            )
        else:
            consumption.scene = scene
            if scene_resource_code:
                consumption.scene_resource_type = scene_resource_type
                consumption.scene_resource_code = scene_resource_code
            if scene_subtype and not consumption.scene_subtype:
                consumption.scene_subtype = scene_subtype
            consumption.platform = platform
            consumption.mode = mode
            consumption.model_provider = model_provider
            consumption.model_id = model_id
            consumption.input_tokens += max(0, input_tokens)
            consumption.output_tokens += max(0, output_tokens)
            consumption.total_tokens += max(0, input_tokens) + max(0, output_tokens)
            consumption.standard_tokens += standard_tokens
            consumption.expected_energy += expected_energy
            consumption.actual_energy += actual_energy
            consumption.energy_balance_after = after
            consumption.consumption_amount += consumption_amount
            consumption.save(update_fields=[
                'scene', 'scene_resource_type', 'scene_resource_code', 'scene_subtype',
                'platform', 'mode', 'model_provider', 'model_id', 'input_tokens',
                'output_tokens', 'total_tokens', 'standard_tokens',
                'expected_energy', 'actual_energy', 'energy_balance_after',
                'consumption_amount', 'modified_time',
            ])
        if consumption_type in {
            ZZEnergyConsumption.Type.MODEL,
            ZZEnergyConsumption.Type.VIDEO,
        }:
            ZZEnergyConsumptionDetail.objects.create(
                consumption=consumption,
                feature_code=detail_feature_code or feature_code,
                mode=mode,
                model_provider=model_provider,
                model_id=model_id,
                input_tokens=max(0, input_tokens),
                output_tokens=max(0, output_tokens),
                total_tokens=max(0, input_tokens) + max(0, output_tokens),
                standard_tokens=standard_tokens,
            )
        cls.create_consumption_energy_detail(
            user=user,
            consumption=consumption,
            actual_energy=actual_energy,
            remaining_energy=available_balance - actual_energy,
            remark=(
                'OpenMaic课程解锁'
                if consumption_type == ZZEnergyConsumption.Type.VIDEO
                else 'AI功能消耗'
            ),
            idempotency_key=(
                f'consumption:{consumption.id}:{detail_feature_code or "main"}:'
                f'{uuid.uuid4().hex}'
            ),
            lots=lots,
        )
        return consumption
