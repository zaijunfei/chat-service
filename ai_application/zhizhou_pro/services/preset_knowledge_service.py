import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Optional, List, Dict

from langchain.schema import HumanMessage

from app.models import PromptTemplate
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.models.preset import ZZPresetCourse, ZZPresetKnowledgePoint
from zhizhou_pro.models.energy import ZZEnergyConsumptionDetail, ZZEnergySceneModeConfig
from zhizhou_pro.services.energy_service import EnergyService

logger = logging.getLogger(__name__)

APP_NO_KP_MATCH = "zhizhou_pro_preset_kp_match"
APP_NO_CHAPTER_IDENTIFY = "zhizhou_pro_kg_identify"

MAX_RETRIES = 3
RETRY_DELAY = 2


@dataclass
class MatchResult:
    """预制知识点匹配结果；命中后下游认 id，不再按名二次 resolve。"""
    name: str
    matched: bool = False
    preset_kp_id: Optional[int] = None
    qgs_knowledge_id: Optional[int] = None
    chapter_name: Optional[str] = None


def _match_result_from_kp(kp: ZZPresetKnowledgePoint) -> MatchResult:
    chapter_name = None
    if kp.chapter_id and kp.chapter:
        chapter_name = kp.chapter.name
    return MatchResult(
        name=kp.name,
        matched=True,
        preset_kp_id=kp.id,
        qgs_knowledge_id=kp.qgs_knowledge_id,
        chapter_name=chapter_name,
    )


def _unmatched(name: str) -> MatchResult:
    return MatchResult(name=name, matched=False)


def lookup_preset_knowledge(
    knowledge_name: str,
    core_course_name: str,
    qgs_knowledge_id: Optional[int] = None,
    chapter_name: Optional[str] = None,
) -> Optional[ZZPresetKnowledgePoint]:
    """
    查找预制知识点。
    有 qgs_knowledge_id 时按 id 查（优先）；否则按课+名，可选再限章。
    """
    if qgs_knowledge_id:
        qs = ZZPresetKnowledgePoint.objects.filter(
            qgs_knowledge_id=qgs_knowledge_id,
            is_deleted=False,
        ).select_related('chapter', 'course')
        if core_course_name:
            qs = qs.filter(
                course__core_course_name=core_course_name,
                course__is_deleted=False,
            )
        return qs.first()

    if not knowledge_name or not core_course_name:
        return None
    qs = ZZPresetKnowledgePoint.objects.filter(
        name=knowledge_name,
        course__core_course_name=core_course_name,
        course__is_deleted=False,
        is_deleted=False,
    ).select_related('chapter', 'course')
    if chapter_name:
        qs = qs.filter(chapter__name=chapter_name)
    return qs.order_by('id').first()


def resolve_qgs_knowledge_id(
    knowledge_name: str,
    core_course_name: str,
    qgs_knowledge_id: Optional[int] = None,
) -> Optional[int]:
    """命中预制知识点时返回关联的 qgs_knowledge_id。优先认传入的 id。"""
    if qgs_knowledge_id:
        return qgs_knowledge_id
    kp = lookup_preset_knowledge(knowledge_name, core_course_name)
    if kp and kp.qgs_knowledge_id:
        return kp.qgs_knowledge_id
    return None


def _get_chapter_name_by_knowledge(
    knowledge_name: str,
    core_course_name: str,
    qgs_knowledge_id: Optional[int] = None,
) -> Optional[str]:
    """通过预制知识点反查所属章节。有 qgs_knowledge_id 时按 id；否则按名（同名取第一条）。"""
    kp = lookup_preset_knowledge(
        knowledge_name,
        core_course_name,
        qgs_knowledge_id=qgs_knowledge_id,
    )
    if kp and kp.chapter:
        return kp.chapter.name
    return None


def _load_course_preset_kps(core_course_name: str) -> List[ZZPresetKnowledgePoint]:
    course = ZZPresetCourse.objects.filter(
        core_course_name=core_course_name, is_deleted=False
    ).first()
    if not course:
        return []
    return list(
        ZZPresetKnowledgePoint.objects.filter(course=course, is_deleted=False)
        .select_related('chapter')
        .order_by('sort', 'id')
    )


def match_knowledge_point(
    llm_knowledge_name: str,
    core_course_name: str,
    agent_tracing_log=None,
    agent_task=None,
    consumption=None,
    consumption_config_feature_code: str = ZZEnergySceneModeConfig.Feature.INTERNAL,
    consumption_mode: Optional[str] = None,
) -> MatchResult:
    """
    将模型自由生成的知识点名称匹配到预制知识点。
    流程：精确匹配（同名取第一条）→ LLM 先选章再在章内匹配 → 整课全量 LLM 兜底 → 仍失败保留原名。
    命中时 MatchResult 带上该条 KP 的 qgs_knowledge_id / chapter，下游勿再按名 resolve。
    """
    if not llm_knowledge_name:
        return _unmatched(llm_knowledge_name or '')

    preset_kps = _load_course_preset_kps(core_course_name)
    if not preset_kps:
        return _unmatched(llm_knowledge_name)

    # 精确匹配：同名取第一条
    same_name = [kp for kp in preset_kps if kp.name == llm_knowledge_name]
    if same_name:
        return _match_result_from_kp(same_name[0])

    # 1) 先匹配章节，再在该章知识点中匹配
    chapter_names = []
    seen = set()
    for kp in preset_kps:
        if kp.chapter_id and kp.chapter and kp.chapter.name not in seen:
            seen.add(kp.chapter.name)
            chapter_names.append(kp.chapter.name)

    if chapter_names:
        chapter_name = _llm_match_chapter_for_knowledge(
            llm_knowledge_name, core_course_name, chapter_names,
            agent_tracing_log=agent_tracing_log, agent_task=agent_task,
            consumption=consumption,
            consumption_config_feature_code=consumption_config_feature_code,
            consumption_mode=consumption_mode,
        )
        if chapter_name:
            chapter_kps = [
                kp for kp in preset_kps
                if kp.chapter_id and kp.chapter and kp.chapter.name == chapter_name
            ]
            matched = _llm_match_knowledge_points_with_id(
                [llm_knowledge_name], chapter_kps,
                agent_tracing_log=agent_tracing_log, agent_task=agent_task,
                consumption=consumption,
                consumption_config_feature_code=consumption_config_feature_code,
                consumption_mode=consumption_mode,
            )
            if matched and matched[0]:
                return _match_result_from_kp(matched[0])

    # 2) 整课全量兜底
    matched = _llm_match_knowledge_points_with_id(
        [llm_knowledge_name], preset_kps,
        agent_tracing_log=agent_tracing_log, agent_task=agent_task,
        consumption=consumption,
        consumption_config_feature_code=consumption_config_feature_code,
        consumption_mode=consumption_mode,
    )
    if matched and matched[0]:
        return _match_result_from_kp(matched[0])
    return _unmatched(llm_knowledge_name)


def match_knowledge_points_batch(
    llm_knowledge_names: List[str],
    core_course_name: str,
    agent_tracing_log=None,
    agent_task=None,
    consumption=None,
    consumption_config_feature_code: str = ZZEnergySceneModeConfig.Feature.INTERNAL,
    consumption_mode: Optional[str] = None,
) -> List[MatchResult]:
    """批量匹配：逐个走 match_knowledge_point（含先章再点 + 整课兜底）。"""
    return [
        match_knowledge_point(
            name, core_course_name,
            agent_tracing_log=agent_tracing_log,
            agent_task=agent_task,
            consumption=consumption,
            consumption_config_feature_code=consumption_config_feature_code,
            consumption_mode=consumption_mode,
        )
        for name in llm_knowledge_names
    ]


def _llm_match_chapter_for_knowledge(
    knowledge_name: str,
    core_course_name: str,
    chapter_names: List[str],
    agent_tracing_log=None,
    agent_task=None,
    consumption=None,
    consumption_config_feature_code: str = ZZEnergySceneModeConfig.Feature.INTERNAL,
    consumption_mode: Optional[str] = None,
) -> Optional[str]:
    """LLM 为知识点选择所属章节，必须返回候选列表内名称。"""
    prompt_template = PromptTemplate.objects.filter(
        app_no=APP_NO_CHAPTER_IDENTIFY, is_deleted=False
    ).first()
    if not prompt_template:
        logger.warning(f"未找到章节识别 PromptTemplate（app_no={APP_NO_CHAPTER_IDENTIFY}）")
        return None

    chapter_text = "\n".join(chapter_names)
    prompt = (prompt_template.prompt_content
              .replace('{core_course_name}', core_course_name)
              .replace('{chapter_text}', chapter_text)
              .replace('{knowledge_name}', knowledge_name))
    messages = [HumanMessage(content=prompt)]
    internal_model_config = EnergyService.get_internal_model_config()

    for attempt in range(MAX_RETRIES):
        try:
            llm_service = LangChainLLMInvoke(
                model_provider=internal_model_config.model_provider,
                model_id=internal_model_config.model_id,
                model_params=internal_model_config.model_params,
                stream=False,
            )
            response = llm_service.run_with_failover(
                messages,
                scene='preset_chapter_match',
                request_id=getattr(agent_task, 'id', ''),
            )
            if agent_tracing_log and agent_task:
                agent_tracing_log.add_tracing_by_llm_result(
                    'preset_chapter_match',
                    f"预制章节匹配: {knowledge_name}",
                    response,
                    incr_tokens=True,
                )
            EnergyService.append_pending_consumption_step(
                consumption=consumption,
                detail_feature_code=ZZEnergyConsumptionDetail.Feature.PRESET_CHAPTER_MATCH,
                llm_result=response,
                fallback_config_feature_code=consumption_config_feature_code,
                fallback_mode=consumption_mode,
            )
            raw = response.message.content.strip() if hasattr(response, 'message') else str(response).strip()
            raw = re.sub(r"^```(json)?\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw).strip()
            # 兼容纯章节名或 JSON
            if raw in chapter_names:
                return raw
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    name = parsed.get('chapter_name') or parsed.get('name') or ''
                    if name in chapter_names:
                        return name
                elif isinstance(parsed, str) and parsed in chapter_names:
                    return parsed
            except json.JSONDecodeError:
                # 取第一行尝试
                first_line = raw.splitlines()[0].strip().strip('"').strip("'")
                if first_line in chapter_names:
                    return first_line
        except ModelFailoverError:
            raise
        except Exception as e:
            logger.warning(f"预制章节匹配失败（第{attempt + 1}次）：{e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)
    return None


def _llm_match_knowledge_points_with_id(
    llm_names: List[str],
    preset_kps: List[ZZPresetKnowledgePoint],
    agent_tracing_log=None,
    agent_task=None,
    consumption=None,
    consumption_config_feature_code: str = ZZEnergySceneModeConfig.Feature.INTERNAL,
    consumption_mode: Optional[str] = None,
) -> List[Optional[ZZPresetKnowledgePoint]]:
    """
    LLM 匹配预制知识点，候选带 id；优先用返回的 id 取唯一 KP。
    返回与 llm_names 等长的 KP 列表，失败为 None。
    """
    if not llm_names or not preset_kps:
        return [None] * len(llm_names)

    prompt_template = PromptTemplate.objects.filter(
        app_no=APP_NO_KP_MATCH, is_deleted=False
    ).first()
    if not prompt_template:
        logger.warning(f"未找到预制知识点匹配 PromptTemplate（app_no={APP_NO_KP_MATCH}），跳过匹配")
        return [None] * len(llm_names)

    id_map = {kp.id: kp for kp in preset_kps}
    name_to_kps: Dict[str, List[ZZPresetKnowledgePoint]] = {}
    for kp in preset_kps:
        name_to_kps.setdefault(kp.name, []).append(kp)
    preset_text = "\n".join([f"- ID: {kp.id} | 名称: {kp.name}" for kp in preset_kps])
    input_text = "\n".join([f"- {name}" for name in llm_names])

    prompt = (prompt_template.prompt_content
              .replace('{preset_knowledge_points}', preset_text)
              .replace('{input_knowledge_points}', input_text))
    messages = [HumanMessage(content=prompt)]
    internal_model_config = EnergyService.get_internal_model_config()

    for attempt in range(MAX_RETRIES):
        try:
            llm_service = LangChainLLMInvoke(
                model_provider=internal_model_config.model_provider,
                model_id=internal_model_config.model_id,
                model_params=internal_model_config.model_params,
                stream=False,
            )
            response = llm_service.run_with_failover(
                messages,
                scene='preset_kp_match',
                request_id=getattr(agent_task, 'id', ''),
            )

            if agent_tracing_log and agent_task:
                agent_tracing_log.add_tracing_by_llm_result(
                    'preset_kp_match',
                    f"预制知识点匹配: {llm_names}",
                    response,
                    incr_tokens=True,
                )
            EnergyService.append_pending_consumption_step(
                consumption=consumption,
                detail_feature_code=ZZEnergyConsumptionDetail.Feature.PRESET_KP_MATCH,
                llm_result=response,
                fallback_config_feature_code=consumption_config_feature_code,
                fallback_mode=consumption_mode,
            )

            raw = response.message.content.strip()
            raw = re.sub(r"^```(json)?\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
            raw = raw.strip()

            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                raise ValueError(f"返回非列表: {type(parsed)}")

            result: List[Optional[ZZPresetKnowledgePoint]] = []
            for item in parsed:
                matched_kp = None
                if isinstance(item, dict):
                    raw_id = item.get("id") or item.get("matched_id") or item.get("knowledge_id")
                    if raw_id not in (None, ""):
                        try:
                            matched_kp = id_map.get(int(raw_id))
                        except (TypeError, ValueError):
                            pass
                    if not matched_kp:
                        candidate = item.get("matched") or item.get("name") or item.get("knowledge_name")
                        kps = name_to_kps.get(candidate) or []
                        if kps:
                            matched_kp = kps[0]
                elif isinstance(item, str):
                    kps = name_to_kps.get(item) or []
                    if kps:
                        matched_kp = kps[0]
                result.append(matched_kp)

            while len(result) < len(llm_names):
                result.append(None)
            return result[:len(llm_names)]

        except ModelFailoverError:
            raise
        except Exception as e:
            logger.warning(f"预制知识点匹配失败（第{attempt + 1}次）：{e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY)

    return [None] * len(llm_names)
