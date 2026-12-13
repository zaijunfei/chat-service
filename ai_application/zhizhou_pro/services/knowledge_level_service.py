"""用户知识点一/二级挂载辅助（408 + 考研数学）。

1) 有 qgs_knowledge_id：经 QGSKnowledgeBlock → 层级表原串全等解析
2) 无 qgs 或解析失败：LLM 在层级表候选内先选一级再选二级（必须落在候选内）
仅 COURSE_CODES_WITH_LEVELS；已有 level_two_id 不覆盖。
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Optional

from langchain.schema import HumanMessage

from app.models import PromptTemplate
from app.models.qgs_webapp import QGSKnowledgeBlock
from zhizhou_pro.constants.knowledge_level import (
    COURSE_CODES_MATH,
    COURSE_CODES_WITH_LEVELS,
    COURSE_NAME_BY_CODE,
)
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.models.knowledge_level import ZZKnowledgeLevelOne, ZZKnowledgeLevelTwo
from zhizhou_pro.services.energy_service import EnergyService

logger = logging.getLogger(__name__)

APP_NO_LEVEL_ONE_MATCH = 'zhizhou_pro_kg_level_one_match'
APP_NO_LEVEL_TWO_MATCH = 'zhizhou_pro_kg_level_two_match'
MAX_RETRIES = 3
RETRY_DELAY = 2


def _course_aware_prompt(
    prompt_content: str,
    core_course_code: str,
    course_name: str,
) -> str:
    """旧提示词以408命名；数学课程复用时切换为对应课程语境。"""
    if core_course_code not in COURSE_CODES_MATH:
        return prompt_content
    return (
        prompt_content
        .replace('408计算机学科', course_name)
        .replace('408计算机', course_name)
        .replace('408学科', course_name)
        .replace('408知识块', f'{course_name}知识块')
    )


def supports_knowledge_levels(core_course_code: Optional[str]) -> bool:
    """是否走一/二级知识块挂载（408 + 考研数学三门）。"""
    return bool(core_course_code) and core_course_code in COURSE_CODES_WITH_LEVELS


def resolve_levels(
    qgs_knowledge_id: Optional[int],
    core_course_code: Optional[str] = None,
) -> tuple[Optional[ZZKnowledgeLevelOne], Optional[ZZKnowledgeLevelTwo]]:
    if not qgs_knowledge_id:
        return None, None
    if core_course_code and not supports_knowledge_levels(core_course_code):
        return None, None

    qs = QGSKnowledgeBlock.objects.filter(
        is_deleted=False,
        knowledge_id=qgs_knowledge_id,
    )
    if core_course_code:
        qs = qs.filter(core_course_code=core_course_code)
    else:
        qs = qs.filter(core_course_code__in=COURSE_CODES_WITH_LEVELS)

    block = qs.order_by('sort_order', 'id').values(
        'core_course_code',
        'level_one_name',
        'level_two_name',
    ).first()
    if not block:
        return None, None

    course_code = block['core_course_code'] or ''
    level_one_name = block['level_one_name']
    level_two_name = block['level_two_name']
    if not course_code or level_one_name is None or level_two_name is None:
        return None, None
    if level_one_name == '' or level_two_name == '':
        return None, None
    if not supports_knowledge_levels(course_code):
        return None, None

    level_one = ZZKnowledgeLevelOne.objects.filter(
        is_deleted=False,
        core_course_code=course_code,
        name=level_one_name,
    ).first()
    if level_one is None:
        return None, None

    level_two = ZZKnowledgeLevelTwo.objects.filter(
        is_deleted=False,
        level_one_id=level_one.id,
        name=level_two_name,
    ).first()
    if level_two is None:
        return None, None
    return level_one, level_two


def _strip_llm_raw(raw: str) -> str:
    raw = (raw or '').strip()
    raw = re.sub(r'^```(?:json)?\n?', '', raw)
    raw = re.sub(r'\n?```$', '', raw).strip()
    return raw


def _parse_level_choice(raw: str, *, id_key: str, name_key: str) -> tuple[Optional[int], Optional[str]]:
    text = _strip_llm_raw(raw)
    if not text:
        return None, None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        first = text.splitlines()[0].strip().strip('"').strip("'")
        return None, first or None
    if isinstance(parsed, str):
        return None, parsed
    if not isinstance(parsed, dict):
        return None, None
    raw_id = parsed.get(id_key) or parsed.get('id')
    try:
        choice_id = int(raw_id) if raw_id not in (None, '') else None
    except (TypeError, ValueError):
        choice_id = None
    choice_name = parsed.get(name_key) or parsed.get('name') or ''
    if isinstance(choice_name, str):
        choice_name = choice_name
    else:
        choice_name = ''
    return choice_id, choice_name or None


def _pick_from_candidates(
    *,
    choice_id: Optional[int],
    choice_name: Optional[str],
    by_id: dict,
    by_name: dict,
):
    if choice_id is not None and choice_id in by_id:
        return by_id[choice_id]
    if choice_name is not None and choice_name in by_name:
        return by_name[choice_name]
    return None


def _match_level_with_retry(
    *,
    app_no: str,
    prompt: str,
    id_key: str,
    name_key: str,
    by_id: dict,
    by_name: dict,
    agent_task=None,
    agent_tracing_log=None,
    tracing_scene: str,
    log_label: str,
):
    """调用 LLM → 解析 → 命中候选；调用异常 / 解析失败 / 未命中均重试。"""
    messages = [HumanMessage(content=prompt)]
    internal_model_config = EnergyService.get_internal_model_config()

    for attempt in range(MAX_RETRIES):
        raw = ''
        try:
            llm_service = LangChainLLMInvoke(
                model_provider=internal_model_config.model_provider,
                model_id=internal_model_config.model_id,
                model_params=internal_model_config.model_params,
                stream=False,
            )
            response = llm_service.run_with_failover(
                messages, scene='knowledge_level',
                request_id=getattr(agent_task, 'id', ''),
            )
            if agent_tracing_log and agent_task:
                agent_tracing_log.add_tracing_by_llm_result(
                    tracing_scene,
                    f'{tracing_scene}',
                    response,
                    incr_tokens=True,
                )
            if hasattr(response, 'message'):
                raw = (response.message.content or '').strip()
            else:
                raw = str(response).strip()
        except ModelFailoverError:
            raise
        except Exception as e:
            logger.warning(
                '层级匹配 LLM 失败 %s app_no=%s attempt=%s err=%s',
                log_label, app_no, attempt + 1, e,
            )
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)
            continue

        if not raw:
            logger.warning(
                '层级匹配 LLM 空响应 %s app_no=%s attempt=%s',
                log_label, app_no, attempt + 1,
            )
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)
            continue

        choice_id, choice_name = _parse_level_choice(
            raw, id_key=id_key, name_key=name_key
        )
        picked = _pick_from_candidates(
            choice_id=choice_id,
            choice_name=choice_name,
            by_id=by_id,
            by_name=by_name,
        )
        if picked is not None:
            return picked

        logger.warning(
            '层级匹配解析/未命中候选 %s app_no=%s attempt=%s raw=%s',
            log_label, app_no, attempt + 1, raw[:200],
        )
        if attempt < MAX_RETRIES - 1:
            time.sleep(RETRY_DELAY)

    return None


def match_levels_by_llm(
    *,
    knowledge_name: str,
    core_course_code: str,
    core_course_name: Optional[str] = None,
    agent_task=None,
    agent_tracing_log=None,
) -> tuple[Optional[ZZKnowledgeLevelOne], Optional[ZZKnowledgeLevelTwo]]:
    """无 qgs 时：LLM 在层级表候选中选一级再选二级；必须成对成功。"""
    if not knowledge_name or not supports_knowledge_levels(core_course_code):
        return None, None

    course_name = (
        core_course_name
        or COURSE_NAME_BY_CODE.get(core_course_code)
        or core_course_code
    )

    level_ones = list(
        ZZKnowledgeLevelOne.objects.filter(
            is_deleted=False,
            core_course_code=core_course_code,
        ).order_by('sort', 'id')
    )
    if not level_ones:
        logger.info('一级候选为空，跳过 LLM: code=%s', core_course_code)
        return None, None

    l1_by_id = {item.id: item for item in level_ones}
    l1_by_name = {item.name: item for item in level_ones}
    level_one_text = '\n'.join(
        f'ID: {item.id} | 名称: {item.name}' for item in level_ones
    )

    prompt_one_tpl = PromptTemplate.objects.filter(
        app_no=APP_NO_LEVEL_ONE_MATCH, is_deleted=False
    ).first()
    if not prompt_one_tpl:
        logger.warning('缺少 %s，跳过 LLM 一级匹配', APP_NO_LEVEL_ONE_MATCH)
        return None, None

    prompt_one = (
        _course_aware_prompt(
            prompt_one_tpl.prompt_content,
            core_course_code,
            course_name,
        )
        .replace('{core_course_name}', course_name)
        .replace('{knowledge_name}', knowledge_name)
        .replace('{level_one_text}', level_one_text)
    )
    level_one = _match_level_with_retry(
        app_no=APP_NO_LEVEL_ONE_MATCH,
        prompt=prompt_one,
        id_key='level_one_id',
        name_key='level_one_name',
        by_id=l1_by_id,
        by_name=l1_by_name,
        agent_task=agent_task,
        agent_tracing_log=agent_tracing_log,
        tracing_scene='kg_level_one_match',
        log_label=f'一级 knowledge={knowledge_name}',
    )
    if level_one is None:
        return None, None

    level_twos = list(
        ZZKnowledgeLevelTwo.objects.filter(
            is_deleted=False,
            level_one_id=level_one.id,
        ).order_by('sort', 'id')
    )
    if not level_twos:
        logger.info('一级[%s]下无二级候选，放弃', level_one.name)
        return None, None

    l2_by_id = {item.id: item for item in level_twos}
    l2_by_name = {item.name: item for item in level_twos}
    level_two_text = '\n'.join(
        f'ID: {item.id} | 名称: {item.name}' for item in level_twos
    )

    prompt_two_tpl = PromptTemplate.objects.filter(
        app_no=APP_NO_LEVEL_TWO_MATCH, is_deleted=False
    ).first()
    if not prompt_two_tpl:
        logger.warning('缺少 %s，跳过 LLM 二级匹配', APP_NO_LEVEL_TWO_MATCH)
        return None, None

    prompt_two = (
        _course_aware_prompt(
            prompt_two_tpl.prompt_content,
            core_course_code,
            course_name,
        )
        .replace('{core_course_name}', course_name)
        .replace('{knowledge_name}', knowledge_name)
        .replace('{level_one_name}', level_one.name)
        .replace('{level_two_text}', level_two_text)
    )
    level_two = _match_level_with_retry(
        app_no=APP_NO_LEVEL_TWO_MATCH,
        prompt=prompt_two,
        id_key='level_two_id',
        name_key='level_two_name',
        by_id=l2_by_id,
        by_name=l2_by_name,
        agent_task=agent_task,
        agent_tracing_log=agent_tracing_log,
        tracing_scene='kg_level_two_match',
        log_label=f'二级 knowledge={knowledge_name} level_one={level_one.name}',
    )
    if level_two is None:
        return None, None

    return level_one, level_two


def resolve_or_match_levels(
    *,
    qgs_knowledge_id: Optional[int] = None,
    core_course_code: Optional[str] = None,
    knowledge_name: Optional[str] = None,
    core_course_name: Optional[str] = None,
    allow_llm: bool = True,
    agent_task=None,
    agent_tracing_log=None,
) -> tuple[Optional[ZZKnowledgeLevelOne], Optional[ZZKnowledgeLevelTwo]]:
    level_one, level_two = resolve_levels(qgs_knowledge_id, core_course_code)
    if level_one and level_two:
        return level_one, level_two

    if not allow_llm:
        return None, None
    if not knowledge_name or not supports_knowledge_levels(core_course_code):
        return None, None

    return match_levels_by_llm(
        knowledge_name=knowledge_name,
        core_course_code=core_course_code,
        core_course_name=core_course_name,
        agent_task=agent_task,
        agent_tracing_log=agent_tracing_log,
    )


def level_create_kwargs(
    qgs_knowledge_id: Optional[int] = None,
    core_course_code: Optional[str] = None,
    *,
    knowledge_name: Optional[str] = None,
    core_course_name: Optional[str] = None,
    allow_llm: bool = True,
    agent_task=None,
    agent_tracing_log=None,
) -> dict:
    """供 objects.create(**kwargs) 使用；无法解析/匹配时返回空 dict。"""
    level_one, level_two = resolve_or_match_levels(
        qgs_knowledge_id=qgs_knowledge_id,
        core_course_code=core_course_code,
        knowledge_name=knowledge_name,
        core_course_name=core_course_name,
        allow_llm=allow_llm,
        agent_task=agent_task,
        agent_tracing_log=agent_tracing_log,
    )
    if level_one is None or level_two is None:
        return {}
    return {
        'level_one_id': level_one.id,
        'level_two_id': level_two.id,
    }


def ensure_knowledge_levels(
    knowledge,
    qgs_knowledge_id: Optional[int] = None,
    core_course_code: Optional[str] = None,
    *,
    knowledge_name: Optional[str] = None,
    core_course_name: Optional[str] = None,
    allow_llm: bool = True,
    agent_task=None,
    agent_tracing_log=None,
) -> bool:
    """已有 KP 缺少层级时补齐；已有 level_two_id 则不改。返回是否写库。"""
    if knowledge is None:
        return False
    if getattr(knowledge, 'level_two_id', None):
        return False

    code = core_course_code or getattr(knowledge, 'core_course_code', None)
    if code and not supports_knowledge_levels(code):
        return False

    qgs_id = qgs_knowledge_id or getattr(knowledge, 'qgs_knowledge_id', None)
    name = knowledge_name or getattr(knowledge, 'name', None)
    level_one, level_two = resolve_or_match_levels(
        qgs_knowledge_id=qgs_id,
        core_course_code=code,
        knowledge_name=name,
        core_course_name=core_course_name,
        allow_llm=allow_llm,
        agent_task=agent_task,
        agent_tracing_log=agent_tracing_log,
    )
    if level_one is None or level_two is None:
        return False

    knowledge.level_one_id = level_one.id
    knowledge.level_two_id = level_two.id
    knowledge.save(update_fields=['level_one_id', 'level_two_id', 'modified_time'])
    return True
