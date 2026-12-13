import logging
from typing import Dict

from django.core.cache import cache

logger = logging.getLogger(__name__)

SUBJECT_CATEGORY_ID_MAP = {
    "408计算机": "TcT7x2dUZfG7BPyAeRNGFM",
    "理学": "18b22be9-487a-4ae0-b73d-734527136cf1",
    "工学": "fb055fd9-b746-4cb7-96ee-5da642f72da2",
    "文学": "d96f0633-605b-443a-ade0-7f671aa4ff84",
    "法学": "2ABkTFgbpdhxN7tvZgMy7N",
    "教育学": "wk6gfVgTYRUnVVmVQhNafP",
    "体育学": "aa4bde41-101b-4853-9ada-bdc58e76fea8",
    "医学": "14be33bf-dbcc-41fd-862b-4d9b3b9ecf85",
    "管理学": "e296501c-10c9-45eb-a1df-8a40e9d57591",
    "哲学": "3bce5a8b-8c93-4b82-bf7d-41b90be74626",
    "经济学": "0b4d753c-506b-456d-9715-26d049b83887",
    "历史学": "392f5783-78fb-4d42-808d-758247bbb09d",
    "农学": "3dac6bfa-e238-44e7-9774-04f3fba44038",
    "军事学": "76731d0f-db34-4c0d-9984-f50758df544a",
    "艺术学": "3c0a620c-6035-489e-8900-aed084627b91",
    "心理学": "WemiAYdCjANUMCnL7jDBC6",
    "其他": "e5e5689a-b436-4544-80de-3bc58613cd3e",
    "公共课": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
    "逻辑学": "LJX7sP3kF9dR2mQ5vB8nZ"
}

CORE_COURSE_NAME_CODE_MAP = {
    "数据结构": "CC_SJJG",
    "计算机网络": "CC_JSXW",
    "计算机组成原理": "CC_JSZZYL",
    "操作系统": "CC_CZXT",
    # 考研数学
    "高等数学（微积分）": "CC_GDSX",
    "线性代数": "CC_XDDS",
    "概率论与数理统计": "CC_GLYSLS",
}

ENGLISH_REAL_PRESET_CHAPTER_NAME = '英语真题'
ENGLISH_WAIKAN_PRESET_CHAPTER_NAME = '外刊阅读'
ENGLISH_SPECIAL_PRESET_CHAPTER_NAMES = (
    ENGLISH_REAL_PRESET_CHAPTER_NAME,
    ENGLISH_WAIKAN_PRESET_CHAPTER_NAME,
)

DEFAULT_AGENT_CODE = 'qa'  # 默认兜底agent code

_CACHE_TTL = 60 * 5  # 缓存5分钟
_CACHE_KEY_AGENT_CONFIG = 'intent_config:agent_config'
_CACHE_KEY_AGENT_FUNCTION = 'intent_config:agent_function'
_CACHE_KEY_DEFAULT_AGENT_ID = 'intent_config:default_agent_id'


def restore_int_keys(raw) -> Dict[int, object]:
    """Redis 用 JSONSerializer 时会把 dict 的 int 键转成 str，读缓存后必须还原。

    否则 `agent_id in allowed_ids`（int 集合）永远不成立，候选集会被过滤成空。
    """
    if not raw:
        return {}
    result = {}
    for key, value in raw.items():
        try:
            result[int(key)] = value
        except (TypeError, ValueError):
            result[key] = value
    return result


def get_default_agent_id() -> int:
    val = cache.get(_CACHE_KEY_DEFAULT_AGENT_ID)
    if val is not None:
        return val
    try:
        from zhizhou_pro.models.agent import ZZAgent
        agent = ZZAgent.objects.get(code=DEFAULT_AGENT_CODE, is_deleted=False)
        cache.set(_CACHE_KEY_DEFAULT_AGENT_ID, agent.id, timeout=_CACHE_TTL)
        return agent.id
    except Exception:
        return 0


def get_agent_config_from_db() -> Dict[int, Dict]:
    val = cache.get(_CACHE_KEY_AGENT_CONFIG)
    if val is not None:
        return restore_int_keys(val)
    try:
        from zhizhou_pro.models.agent import ZZAgent, ZZAgentIntentConfig
        configs = ZZAgentIntentConfig.objects.select_related('agent').filter(
            is_deleted=False, agent__is_deleted=False
        )
        result = {}
        for cfg in configs:
            result[cfg.agent_id] = {
                "name": cfg.agent.name,
                "strong_keywords": cfg.strong_keywords or [],
                "weak_keywords": cfg.weak_keywords or [],
                "strong_patterns": cfg.strong_patterns or "",
                "strong_threshold": cfg.strong_threshold,
                "function": cfg.agent.description or "",
            }
        cache.set(_CACHE_KEY_AGENT_CONFIG, result, timeout=_CACHE_TTL)
        return result
    except Exception:
        return {}


def get_agent_function_from_db() -> Dict[int, str]:
    val = cache.get(_CACHE_KEY_AGENT_FUNCTION)
    if val is not None:
        return restore_int_keys(val)
    try:
        from zhizhou_pro.models import ZZAgent
        agents = ZZAgent.objects.filter(is_deleted=False).exclude(code='qa_summary')
        result = {agent.id: agent.description for agent in agents if agent.description}
        if not result:
            logger.warning(
                'intent_agent_function_empty: zz_pro_agent.description 未配置'
            )
        cache.set(_CACHE_KEY_AGENT_FUNCTION, result, timeout=_CACHE_TTL)
        return result
    except Exception:
        logger.exception('intent_agent_function_query_failed')
        return {}


def get_llm_matchable_preset_chapters(preset_course):
    """获取可供 LLM 章节匹配的预置章节（排除英语真题/外刊阅读等专用章节）。"""
    from zhizhou_pro.models import ZZPresetChapter

    return (
        ZZPresetChapter.objects.filter(
            course=preset_course,
            is_deleted=False,
        )
        .exclude(name__in=ENGLISH_SPECIAL_PRESET_CHAPTER_NAMES)
        .order_by('sort', 'id')
    )


def resolve_preset_chapter_name_for_llm(preset_chapter_name: str | None) -> str | None:
    """英语真题/外刊阅读章节仅用于专用归档，不参与章节匹配短路。"""
    if preset_chapter_name in ENGLISH_SPECIAL_PRESET_CHAPTER_NAMES:
        return None
    return preset_chapter_name
