import time

import logging
from enum import Enum

from app.models import (
    STUserKnowledgeMasteryLevel,
    STKnowledge,
    QGSQuestion,
    ChapterTestPaperQuestionAnswer,
    STQuestion,
    STUserPaperQuestionAnswer,
    QGSTextbookChapterKnowledge,
    IntensivePracticePaperQuestionAnswer,
)

logger = logging.getLogger(__name__)

DAYI_DEEPSEEK_TEXT_MODEL_IDS = frozenset({
    'deepseek-v4-pro',
    'deepseek-flash',
})


class ChatAppScene(Enum):
    NORMAL = 'normal'
    AI_SHUATI = 'ai_shuati'
    SOLVE_QUESTION = 'solve_question'


class ShuatiMode(Enum):
    GENERAL = 'general'  # 综合刷
    CHAPTER = 'chapter'  # 章节刷
    SINGLE_KP = 'single_kp'  # 章节刷单知识点报告
    GENERAL_QA = 'general_qa'  # 综合刷单题解析
    CHAPTER_QA = 'chapter_qa'  # 章节刷单题解析
    CHAPTER_ENHANCE_QA = 'chapter_enhance_qa'  # 章节强化单题解析
    KNOWLEDGE_BLOCK_QA = 'knowledge_block_qa'  # 知识块练习单题解析
    KNOWLEDGE_BLOCK_REPORT_QA = 'knowledge_block_report_qa'  # 知识块练习整卷问答
    MATH_PRACTICE_QA = 'math_practice_qa'  # 学习中心数学刷题单题解析

STCoreCourseSubjectMap = {
    'CC_SJJG': 'TcT7x2dUZfG7BPyAeRNGFM',
    'CC_CZXT': 'TcT7x2dUZfG7BPyAeRNGFM',
    'CC_JSXW': 'TcT7x2dUZfG7BPyAeRNGFM',
    'CC_JSZZYL': 'TcT7x2dUZfG7BPyAeRNGFM',
}

STSubjectIDMap = {
    'CC_SJJG': 'computer science',
    'CC_CZXT': 'computer science',
    'CC_JSXW': 'computer science',
    'CC_JSZZYL': 'computer science',
    # 考研数学：SubjectPrompt.subject_id = math（含公共课 UUID 别名）
    'math': 'math',
    'a1b2c3d4-e5f6-7890-abcd-ef1234567890': 'math',
    'CC_GDSX': 'math',
    'CC_XDDS': 'math',
    'CC_GLYSLS': 'math',
}


def get_user_knowledge_mastery_text(user_id: str, subject_id: str) -> str:
    """
    获取用户知识点掌握情况并转化为文本

    :param user_id: 用户ID
    :param subject_id: 刷题核心课code（scene_info.subject_id）
    :return: 格式化的知识点掌握情况文本
    """
    # scene_info.subject_id 实际承载 CC_CZXT 等核心课 code。
    knowledge_records = STUserKnowledgeMasteryLevel.objects.filter(
        user_id=user_id,
        core_course_code=subject_id
    ).select_related('knowledge')

    if not knowledge_records.exists():
        return ""

    # 构建知识点掌握情况文本
    knowledge_texts = []
    for record in knowledge_records:
        knowledge_name = record.knowledge.name if record.knowledge else "未知知识点"
        text = f"知识点：{knowledge_name}，做过{record.answer_count}次，做对{record.right_count}次"
        knowledge_texts.append(text)

    if not knowledge_texts:
        return ""

    # 组合最终文本
    knowledge_text = "以下是用户目前的知识点掌握情况，回答用户问题时可参考：\n" + "\n".join(knowledge_texts)
    return knowledge_text


class LLMInvoke:

    def extract_shuati_knowledge(self, text: str, subject_id: str) -> list:
        start_time = time.perf_counter()

        try:
            # 获取指定学科的所有知识点名称
            knowledge_objects = STKnowledge.objects.filter(core_course_code=subject_id).values_list('name', flat=True)
            knowledge_names = list(knowledge_objects)

            # 在提示词中使用知识点列表
            extraction_prompt = f"""请从以下文本中提取属于这个学科且必须是在{knowledge_names}中的的知识点列表:
                    文本: {text}
                    要求:
                    1. 只返回知识点名称，用逗号分隔
                    2. 每个知识点必须是该学科的标准术语
                    3. 不要包含解释或其他内容
                    4. 如果没有找到知识点，请返回大写的字母A"""

            # 刷题知识点抽取：子任务固定豆包（llm_scan），非主回答通路
            response = self.llm_scan.invoke(extraction_prompt)
            points = [p.strip() for p in response.content.split(',') if p.strip()]

            model_id = response.response_metadata.get('model_name', '')
            token_usage = response.response_metadata.get("token_usage", {})  # 提取 token 信息
            message_tokens = token_usage.get("prompt_tokens", 0)
            answer_tokens = token_usage.get("completion_tokens", 0)
            total_tokens = token_usage.get("total_tokens", 0)

            latency = time.perf_counter() - start_time

            self.message_tokens += message_tokens
            self.answer_tokens += answer_tokens
            self.total_tokens += total_tokens
            self.response_latency += latency

            self.tracing_log.add_tracing(
                'chat2_extract_shuati_knowledge',
                query=text,
                content=extraction_prompt,
                answer=response.content,
                message_tokens=message_tokens,
                answer_tokens=answer_tokens,
                total_tokens=total_tokens,
                latency=latency,
                model_provider='',
                model_id=model_id,
                model_params={'reasoning_effort': self.reasoning_effort},
            )

            return points if points != ['A'] else []
        except Exception as e:
            logger.error(f"知识点提取失败: {str(e)}")
            return []

    def analyze_knowledge_mastery(self, text: str, subject_id: str) -> dict:
        """
        分析用户输入文本中涉及的知识点及其掌握情况，并打上相应标签

        Args:
            text: 用户输入的文本
            subject_id: 学科ID

        Returns:
            dict: 包含知识点标签信息的字典
        """
        # 1. 提取知识点
        knowledge_points = self.extract_shuati_knowledge(text, subject_id)

        if not knowledge_points:
            return {
                "knowledge_points": [],
                "tagged_knowledge_points": []
            }

        # 2. 获取用户知识点掌握情况
        user_knowledge_records = STUserKnowledgeMasteryLevel.objects.filter(
            user_id=self.user_id,
            core_course_code=subject_id,
            knowledge__name__in=knowledge_points
        ).select_related('knowledge')

        # 构建知识点掌握情况字典
        user_knowledge_dict = {
            record.knowledge.name: record for record in user_knowledge_records
        }

        # 3. 为每个知识点打标签
        tagged_knowledge_points = []
        for point in knowledge_points:
            tag_info = {
                "name": point,
                "tag": "",
                "answer_count": 0,
                "right_count": 0,
                "total_accuracy": 0,

            }

            # 检查用户是否学习过该知识点
            if point in user_knowledge_dict:
                record = user_knowledge_dict[point]
                tag_info["answer_count"] = record.answer_count
                tag_info["right_count"] = record.right_count
                tag_info["total_accuracy"] = record.total_accuracy

                # 知识点打标签
                if record.total_accuracy >= 80:
                    tag_info["tag"] = "已掌握"
                elif 50 <= record.total_accuracy < 80:
                    tag_info["tag"] = "待强化"
                else:
                    tag_info["tag"] = "未掌握"
            else:
                # 用户没有学习过该知识点
                tag_info["tag"] = "未掌握"

            tagged_knowledge_points.append(tag_info)

        return {
            "knowledge_points": knowledge_points,
            "tagged_knowledge_points": tagged_knowledge_points
        }

    def _get_user_practice_result(self) -> dict | None:
        QUESTION_TYPE_MAP = {
            0: '单选题',
            1: '多选题',
            2: '主观题',
        }
        scene_type = self.scene_info.scene
        shuati_mode = self.scene_info.shuati_mode
        question_id = self.scene_info.question_id
        if not (scene_type == ChatAppScene.AI_SHUATI.value and shuati_mode in [
            ShuatiMode.GENERAL_QA.value, ShuatiMode.CHAPTER_QA.value, ShuatiMode.CHAPTER_ENHANCE_QA.value
        ] and question_id):
            return None

        if shuati_mode == ShuatiMode.GENERAL_QA.value:
            question: STQuestion = STQuestion.objects.filter(id=question_id).first()
            if not question:
                return None

            subject_id = question.subject_id
            core_course_code = question.core_course_code

            question_content = question.format_question_content.copy() if question.format_question_content else {}
            if 'type' in question_content:
                question_content['type'] = QUESTION_TYPE_MAP.get(question_content['type'], question_content['type'])
            
            # 格式化为字符串
            question_content = self._format_question_content_to_string(question_content)

            knowledge_ids = question.knowledge_list or []
            knowledge_points = list(STKnowledge.objects.filter(id__in=knowledge_ids).values_list('name', flat=True))

            analysis = question.analysis
            strategy = {
                'strategy_name': '',
                'strategy_description': '',
            }

            user_answer_obj: STUserPaperQuestionAnswer = STUserPaperQuestionAnswer.objects.filter(question=question, user_id=self.user_id).first()
            if not user_answer_obj:
                return None

            if question.question_type == STQuestion.Type.SINGLE:
                user_answer = user_answer_obj.choice_answer[0] if user_answer_obj.choice_answer else ''
            elif question.question_type == STQuestion.Type.SUBJECTIVE:
                user_answer = user_answer_obj.get_subjective_answer_str()
            else:
                return None
                
        elif shuati_mode == ShuatiMode.CHAPTER_QA.value:
            question: QGSQuestion = QGSQuestion.objects.filter(id=question_id).first()
            if not question:
                return None

            subject_id = question.subject.subject_id
            core_course_code = question.core_course_code

            question_content = question.format_question_content.copy() if question.format_question_content else {}
            if 'type' in question_content:
                question_content['type'] = QUESTION_TYPE_MAP.get(question_content['type'], question_content['type'])
            
            # 格式化为字符串
            question_content = self._format_question_content_to_string(question_content)

            knowledge_ids = question.knowledge_list_new or []
            knowledge_points = list(QGSTextbookChapterKnowledge.objects.filter(id__in=knowledge_ids).values_list('name', flat=True))

            analysis = question.analysis
            strategy = {
                'strategy_name': question.strategy.strategy_name,
                'strategy_description': question.strategy.strategy_description,
            }

            user_answer_obj: ChapterTestPaperQuestionAnswer = ChapterTestPaperQuestionAnswer.objects.filter(qgs_question=question, user_id=self.user_id).first()
            if not user_answer_obj:
                return None
            user_answer = user_answer_obj.choice_answer[0] if user_answer_obj.choice_answer else ''
        elif shuati_mode == ShuatiMode.CHAPTER_ENHANCE_QA.value:
            question: QGSQuestion = QGSQuestion.objects.filter(id=question_id).first()
            if not question:
                return None

            subject_id = question.subject.subject_id
            core_course_code = question.core_course_code

            question_content = question.format_question_content.copy() if question.format_question_content else {}
            if 'type' in question_content:
                question_content['type'] = QUESTION_TYPE_MAP.get(question_content['type'], question_content['type'])
            
            # 格式化为字符串
            question_content = self._format_question_content_to_string(question_content)

            knowledge_ids = question.knowledge_list_new or []
            knowledge_points = list(QGSTextbookChapterKnowledge.objects.filter(id__in=knowledge_ids).values_list('name', flat=True))

            analysis = question.analysis
            strategy = {
                'strategy_name': question.strategy.strategy_name,
                'strategy_description': question.strategy.strategy_description,
            }

            user_answer_obj: IntensivePracticePaperQuestionAnswer = IntensivePracticePaperQuestionAnswer.objects.filter(qgs_question=question, user_id=self.user_id).first()
            if not user_answer_obj:
                return None
            user_answer = user_answer_obj.choice_answer[0] if user_answer_obj.choice_answer else ''
        else:
            return None

        return {
            'subject_id': subject_id,
            'core_course_code': core_course_code,
            'strategy': strategy,
            'knowledge_points': knowledge_points,
            'question_content': question_content,
            'analysis': analysis,
            'user_answer': user_answer,
        }

    @staticmethod
    def _format_question_content_to_string(question_content: dict) -> str:
        if not question_content:
            return ""
        
        result_parts = []
        
        # 添加题干
        title = question_content.get('title', '')
        if title:
            result_parts.append(f"题干：{title}")
        
        # 添加选项
        choices = question_content.get('choices', [])
        if choices:
            result_parts.append("选项:")
            for idx, choice in enumerate(choices):
                if isinstance(choice, dict):
                    option_key = choice.get('key', '')
                    option_text = choice.get('text', '')
                    result_parts.append(f"{option_key}. {option_text}")
                elif isinstance(choice, str):
                    # 为字符串格式的选项自动生成 A、B、C、D 等编号
                    option_key = chr(65 + idx)  # 65 是 'A' 的 ASCII 码
                    result_parts.append(f"{option_key}. {choice}")
        
        # 添加答案
        choices_answer = question_content.get('choices_answer', [])
        if choices_answer:
            answer_str = ''.join(choices_answer)
            result_parts.append(f"答案:{answer_str}")
        
        return '\n'.join(result_parts)
