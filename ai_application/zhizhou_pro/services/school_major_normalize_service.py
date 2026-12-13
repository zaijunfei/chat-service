"""
院校 / 专业名标准化：规则匹配优先，未命中时由 LLM 在远程目录候选集中选择。

数据源（年份固定 2026）：
- 院校：GuihuaDataService.get_ky_college_list(year, name)；仅采纳与输入/别名精确相同的项
- 院校 LLM 兜底：API 无精确命中时，从全量 school_list 候选中选择
- 专业：GuihuaDataService.get_ky_college_major_list(year, school_code)
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from langchain.schema import HumanMessage, SystemMessage
from zhizhou_pro.constants.platform import ClientPlatform

from app.models import PromptTemplate
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.guihua_data_service import GuihuaDataService
from zhizhou_pro.services.model_failover_service import ModelFailoverError

logger = logging.getLogger(__name__)

GUIHUA_QUERY_YEAR = '2026'
LLM_NORMALIZE_MAX_RETRIES = 3

APP_NO_SCHOOL = 'zhizhou_pro_kaoyan_planning_normalize_school'
APP_NO_MAJOR = 'zhizhou_pro_kaoyan_planning_normalize_major'
TRACING_TYPE_NORMALIZE_SCHOOL = 'planning_profile_normalize_school'
TRACING_TYPE_NORMALIZE_MAJOR = 'planning_profile_normalize_major'

DEFAULT_SCHOOL_SYSTEM_PROMPT = """你是考研院校名称标准化模块。必须从【候选院校列表】中选出与待标准化院校名最匹配的一项。

要求：
1. 只输出 JSON，不要解释。
2. school 必须与候选列表中某一项完全一致，不得改写、缩写或自造。
3. 若无合理匹配，返回 {{"school": ""}}。"""

DEFAULT_MAJOR_SYSTEM_PROMPT = """你是考研招生专业名称标准化模块。必须从【候选专业列表】中选出与待标准化专业名最匹配的一项。

要求：
1. 只输出 JSON，不要解释。
2. major 必须与候选列表中某一项完全一致，不得改写、缩写或自造。
3. 若无合理匹配，返回 {{"major": ""}}。"""

SCHOOL_ALIAS: dict[str, str] = {
    '清华': '清华大学',
    '北大': '北京大学',
    '复旦': '复旦大学',
    '上交': '上海交通大学',
    '浙大': '浙江大学',
    '中科大': '中国科学技术大学',
    '南大': '南京大学',
    '人大': '中国人民大学',
    '北航': '北京航空航天大学',
    '北理': '北京理工大学',
    '华科': '华中科技大学',
    '武大': '武汉大学',
    '中山': '中山大学',
    '厦大': '厦门大学',
    '哈工大': '哈尔滨工业大学',
    '北邮': '北京邮电大学',
    '南师大': '南京师范大学',
    '苏大':'苏州大学'
}


@dataclass
class MatchedSchoolMajor:
    raw_school: str = ''
    raw_major: str = ''
    school: str = ''
    major: str = ''


@dataclass
class ExtractedTarget:
    target_school: str = ''
    target_major: str = ''


def _get_guihua_query_year() -> str:
    return GUIHUA_QUERY_YEAR


def _clean(text: str) -> str:
    if not text:
        return ''
    return re.sub(r'\s+', '', text.strip())


def _apply_school_alias(name: str) -> str:
    cleaned = _clean(name)
    return SCHOOL_ALIAS.get(cleaned, cleaned)


def _safe_json_loads(text: str) -> dict:
    cleaned = re.sub(r'^```(?:json)?', '', text.strip())
    cleaned = re.sub(r'```$', '', cleaned).strip()
    start = cleaned.find('{')
    end = cleaned.rfind('}') + 1
    if start == -1 or end <= start:
        raise ValueError('未找到JSON结构')
    data = json.loads(cleaned[start:end], strict=False)
    if not isinstance(data, dict):
        raise ValueError('JSON根节点必须为对象')
    return data


def _format_name_list(names: list[str]) -> str:
    if not names:
        return '（无候选）'
    return '\n'.join(f'{idx}. {name}' for idx, name in enumerate(names, start=1))


def _normalize_remote_dict_list(data) -> list[dict]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ('data', 'list', 'results', 'items'):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _lookup_schools_by_name(school_name: str) -> list[dict[str, str]]:
    """调用 /college/school_list/，按院校名查询，返回 [{name, code}, ...]。"""
    year = _get_guihua_query_year()
    name = (school_name or '').strip()
    if not year or not name:
        return []

    try:
        data = GuihuaDataService.get_ky_college_list({
            'year': year,
            'name': name,
        })
    except Exception as e:
        logger.warning('lookup_schools_by_name_failed name=%s err=%s', name, e)
        return []

    schools: list[dict[str, str]] = []
    for item in _normalize_remote_dict_list(data):
        school = (item.get('name') or '').strip()
        code = (item.get('code') or '').strip()
        if school and code:
            schools.append({'name': school, 'code': code})
    return schools


def _filter_exact_school_matches(
    schools: list[dict[str, str]],
    query_names: list[str],
) -> list[dict[str, str]]:
    """从 API 模糊结果中筛出与 query（去空格后）完全相同的院校。"""
    cleaned_queries = {_clean(name) for name in query_names if name}
    if not cleaned_queries:
        return []

    exact_matches: list[dict[str, str]] = []
    seen_names: set[str] = set()
    for item in schools:
        name = (item.get('name') or '').strip()
        if not name or _clean(name) not in cleaned_queries:
            continue
        if name in seen_names:
            continue
        seen_names.add(name)
        exact_matches.append(item)
    return exact_matches


def get_all_school_records() -> list[dict[str, str]]:
    """拉全量 school_list，按校名去重；每次调用均请求远程 API。"""
    year = _get_guihua_query_year()
    if not year:
        return []

    try:
        data = GuihuaDataService.get_ky_college_list({'year': year})
    except Exception as e:
        logger.warning('get_all_school_records_failed year=%s err=%s', year, e)
        return []

    seen: set[str] = set()
    records: list[dict[str, str]] = []
    for item in _normalize_remote_dict_list(data):
        name = (item.get('name') or '').strip()
        code = (item.get('code') or '').strip()
        if not name or not code or name in seen:
            continue
        seen.add(name)
        records.append({'name': name, 'code': code})
    return records


def get_major_candidates_by_school_code(school_code: str) -> list[str]:
    """调用 /college/school_major_list/，返回指定院校的专业名去重列表。"""
    year = _get_guihua_query_year()
    code = (school_code or '').strip()
    if not year or not code:
        return []

    try:
        data = GuihuaDataService.get_ky_college_major_list({
            'year': year,
            'school_code': code,
        })
    except Exception as e:
        logger.warning('get_major_candidates_failed school_code=%s err=%s', code, e)
        return []

    seen: set[str] = set()
    result: list[str] = []
    for item in _normalize_remote_dict_list(data):
        name = (item.get('name') or '').strip()
        if not name or name in seen:
            continue
        seen.add(name)
        result.append(name)
    return result


def _resolve_school_pair(
    raw_school: str,
    *,
    use_llm: bool = False,
    agent_tracing_log: AgentTracingLog | None = None,
) -> tuple[str, str] | None:
    """将 LLM 提取的校名解析为 (标准校名, school_code)。"""
    cleaned = _clean(raw_school)
    if not cleaned:
        return None

    query_names = []
    for name in (_apply_school_alias(cleaned), cleaned):
        if name and name not in query_names:
            query_names.append(name)

    for query_name in query_names:
        schools = _lookup_schools_by_name(query_name)
        exact_matches = _filter_exact_school_matches(schools, query_names)
        if exact_matches:
            first = exact_matches[0]
            return first['name'], first['code']

    if use_llm:
        all_schools = get_all_school_records()
        picked_name = _llm_pick_school(
            raw_school,
            [item['name'] for item in all_schools],
            agent_tracing_log=agent_tracing_log,
        )
        if picked_name:
            for item in all_schools:
                if item['name'] == picked_name:
                    return item['name'], item['code']

    return None


def _call_normalize_llm(
    app_no: str,
    default_system: str,
    user_content: str,
    *,
    tracing_type: str = '',
    tracing_query: str = '',
    agent_tracing_log: AgentTracingLog | None = None,
) -> str:
    prompt_template = PromptTemplate.objects.filter(app_no=app_no, is_deleted=False).first()
    if prompt_template and prompt_template.prompt_content:
        system_prompt = prompt_template.prompt_content
    else:
        system_prompt = default_system

    internal_model_config = EnergyService.get_internal_model_config()

    llm_service = LangChainLLMInvoke(
        model_provider=internal_model_config.model_provider,
        model_id=internal_model_config.model_id,
        model_params=internal_model_config.model_params,
        stream=False,
    )
    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_content),
    ]
    llm_result = llm_service.run_with_failover(
        messages, scene='school_major_normalize',
        request_id=(agent_tracing_log.get_agent_task().id if agent_tracing_log else ''),
    )
    if agent_tracing_log and tracing_type:
        agent_tracing_log.add_tracing_by_llm_result(
            tracing_type,
            tracing_query,
            llm_result,
            incr_tokens=True,
        )
        detail_feature_codes = {
            TRACING_TYPE_NORMALIZE_SCHOOL: (
                'target_college_normalize_school'
            ),
            TRACING_TYPE_NORMALIZE_MAJOR: (
                'target_college_normalize_major'
            ),
        }
        detail_feature_code = detail_feature_codes.get(tracing_type)
        if detail_feature_code:
            from zhizhou_pro.models.energy import (
                ZZEnergyConsumption,
                ZZEnergyConsumptionDetail,
            )
            from zhizhou_pro.services.energy_service import EnergyService

            agent_task = agent_tracing_log.get_agent_task()
            EnergyService.append_task_consumption_step(
                agent_task=agent_task,
                consumption_feature_code=(
                    ZZEnergyConsumption.Feature.TARGET_COLLEGE_EXTRACTION
                ),
                detail_feature_code=detail_feature_code,
                llm_result=llm_result,
                platform=ClientPlatform.PC,
            )
    if hasattr(llm_result, 'message'):
        text = (llm_result.message.content or '').strip()
    else:
        text = str(llm_result).strip()
    if not text:
        raise ValueError('LLM返回内容为空')
    return text


def _llm_pick_school(
    raw_school: str,
    candidates: list[str],
    *,
    agent_tracing_log: AgentTracingLog | None = None,
) -> str | None:
    """API 按名查不到时，从全量 school_list 候选中选出标准校名。"""
    if not raw_school or not candidates:
        return None

    valid_schools = set(candidates)
    user_content = (
        f"【候选院校列表】（已去重，共 {len(candidates)} 项）\n"
        f"{_format_name_list(candidates)}\n\n"
        f"【待标准化院校名】\n{raw_school}\n\n"
        '请输出 JSON：{"school": "..."}'
    )
    for attempt in range(1, LLM_NORMALIZE_MAX_RETRIES + 1):
        try:
            data = _safe_json_loads(_call_normalize_llm(
                APP_NO_SCHOOL,
                DEFAULT_SCHOOL_SYSTEM_PROMPT,
                user_content,
                tracing_type=TRACING_TYPE_NORMALIZE_SCHOOL,
                tracing_query=raw_school,
                agent_tracing_log=agent_tracing_log,
            ))
            school = (data.get('school') or '').strip()
            if school in valid_schools:
                return school
            logger.warning(
                'llm_pick_school_invalid raw=%s school=%s attempt=%s/%s',
                raw_school, school, attempt, LLM_NORMALIZE_MAX_RETRIES,
            )
        except ModelFailoverError:
            raise
        except Exception as e:
            logger.warning(
                'llm_pick_school_failed raw=%s attempt=%s/%s err=%s',
                raw_school, attempt, LLM_NORMALIZE_MAX_RETRIES, e,
            )
    return None


def _llm_pick_major(
    raw_major: str,
    school: str,
    candidates: list[str],
    *,
    agent_tracing_log: AgentTracingLog | None = None,
) -> str | None:
    if not raw_major or not school or not candidates:
        return None

    valid_majors = set(candidates)
    user_content = (
        f"【所属院校】\n{school}\n\n"
        f"【候选专业列表】（已去重，共 {len(candidates)} 项）\n"
        f"{_format_name_list(candidates)}\n\n"
        f"【待标准化专业名】\n{raw_major}\n\n"
        '请输出 JSON：{"major": "..."}'
    )
    for attempt in range(1, LLM_NORMALIZE_MAX_RETRIES + 1):
        try:
            data = _safe_json_loads(_call_normalize_llm(
                APP_NO_MAJOR,
                DEFAULT_MAJOR_SYSTEM_PROMPT,
                user_content,
                tracing_type=TRACING_TYPE_NORMALIZE_MAJOR,
                tracing_query=raw_major,
                agent_tracing_log=agent_tracing_log,
            ))
            major = (data.get('major') or '').strip()
            if major in valid_majors:
                return major
            logger.warning(
                'llm_pick_major_invalid school=%s raw=%s major=%s attempt=%s/%s',
                school, raw_major, major, attempt, LLM_NORMALIZE_MAX_RETRIES,
            )
        except ModelFailoverError:
            raise
        except Exception as e:
            logger.warning(
                'llm_pick_major_failed school=%s raw=%s attempt=%s/%s err=%s',
                school, raw_major, attempt, LLM_NORMALIZE_MAX_RETRIES, e,
            )
    return None


def _match_major_by_rules(school_code: str, raw_major: str) -> str:
    if not school_code or not raw_major:
        return ''

    cleaned_major = _clean(raw_major)
    candidates = get_major_candidates_by_school_code(school_code)
    if not cleaned_major or not candidates:
        return ''

    for name in candidates:
        if _clean(name) == cleaned_major:
            return name

    contains_majors = [name for name in candidates if cleaned_major in _clean(name)]
    if len(contains_majors) == 1:
        return contains_majors[0]
    if len(contains_majors) > 1:
        return contains_majors[0]
    return ''


def _try_rule_normalize(raw_school: str, raw_major: str) -> MatchedSchoolMajor | None:
    if not raw_school and not raw_major:
        return None

    resolved = _resolve_school_pair(raw_school, use_llm=False)
    if not resolved:
        return None

    school, school_code = resolved
    major = _match_major_by_rules(school_code, raw_major) if raw_major else ''
    if not school or not major:
        return None

    return MatchedSchoolMajor(
        raw_school=raw_school,
        raw_major=raw_major,
        school=school,
        major=major,
    )


def _normalize_with_llm(
    raw_school: str,
    raw_major: str,
    *,
    agent_tracing_log: AgentTracingLog | None = None,
) -> MatchedSchoolMajor | None:
    if not raw_school or not raw_major:
        return None

    resolved = _resolve_school_pair(
        raw_school,
        use_llm=True,
        agent_tracing_log=agent_tracing_log,
    )
    if not resolved:
        return None

    school, school_code = resolved
    major = _match_major_by_rules(school_code, raw_major)
    if not major:
        major = _llm_pick_major(
            raw_major,
            school,
            get_major_candidates_by_school_code(school_code),
            agent_tracing_log=agent_tracing_log,
        )
        if not major:
            return None

    return MatchedSchoolMajor(
        raw_school=raw_school,
        raw_major=raw_major,
        school=school,
        major=major,
    )


def normalize_target(
    target_school: str,
    target_major: str = '',
    *,
    use_llm: bool = True,
    agent_tracing_log: AgentTracingLog | None = None,
) -> MatchedSchoolMajor | None:
    raw_school = (target_school or '').strip()
    raw_major = (target_major or '').strip()
    if not raw_school and not raw_major:
        return None

    matched = _try_rule_normalize(raw_school, raw_major)
    if matched:
        return matched

    if use_llm:
        return _normalize_with_llm(
            raw_school,
            raw_major,
            agent_tracing_log=agent_tracing_log,
        )
    return None


def normalize_targets(
    targets: list[ExtractedTarget | dict],
    *,
    use_llm: bool = True,
    agent_tracing_log: AgentTracingLog | None = None,
) -> list[MatchedSchoolMajor]:
    """批量标准化，按 (school, major) 去重，保留 LLM 数组中的首次出现顺序。"""
    results: list[MatchedSchoolMajor] = []
    seen: set[tuple[str, str]] = set()

    for item in targets:
        if isinstance(item, dict):
            item = ExtractedTarget(
                target_school=item.get('target_school') or '',
                target_major=item.get('target_major') or '',
            )
        matched = normalize_target(
            item.target_school,
            item.target_major,
            use_llm=use_llm,
            agent_tracing_log=agent_tracing_log,
        )
        if not matched:
            continue
        key = (matched.school, matched.major)
        if key in seen:
            continue
        seen.add(key)
        results.append(matched)

    return results
