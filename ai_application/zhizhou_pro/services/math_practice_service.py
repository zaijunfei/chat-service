"""学习中心数学三门：按知识点抽题 / 恢复未完成轮 / 再练一轮。

复用刻意练习表 zz_pro_dp_user_state / zz_pro_dp_round：
- scene = math_practice
- difficulty 固定为 0（数学不分难度，与 408 的 1/2/3 隔离）
"""

from __future__ import annotations

from string import ascii_uppercase

from django.core.exceptions import ObjectDoesNotExist

from app.models import QGSQuestion
from app.models.qgs_webapp import QGSTextbookChapterKnowledge

from zhizhou_pro.models import ZZDPAnswer, ZZDPRound, ZZUser

MATH_SCENE = ZZDPRound.Scene.MATH_PRACTICE


class MathPracticeRoundService:
    """数学刷题抽题：题池来自知识点关联的 ai_qgs_app_question。"""

    @classmethod
    def chat_practice_context(
            cls,
            *,
            mp_user_id: str,
            round_id: str | int,
            question_id: str | int,
    ) -> dict | None:
        """单题答疑上下文：按本轮 round_id + QGS question_id 取题干与作答。

        对齐知识块 chat_practice_context 返回字段，供 mp_shuati_qa 注入提示词。
        查不到轮次/作答/题目时降级为 None。
        """
        mp_user_id = str(mp_user_id or '')
        round_id = str(round_id or '')
        question_id = str(question_id or '')
        if not mp_user_id or not round_id.isdigit() or not question_id.isdigit():
            return None

        user = ZZUser.objects.filter(
            mp_user_id=mp_user_id, is_deleted=False,
        ).exclude(mp_user_id='').first()
        if not user:
            return None

        round_obj = ZZDPRound.objects.filter(
            is_deleted=False,
            id=int(round_id),
            user=user,
            scene=MATH_SCENE,
        ).first()
        if not round_obj:
            return None

        qid = int(question_id)
        if qid not in (round_obj.question_ids or []):
            return None

        answer = ZZDPAnswer.objects.filter(
            is_deleted=False, round_id=round_obj.id, qgs_question_id=qid,
        ).first()
        if not answer:
            return None

        question = QGSQuestion.objects.filter(id=qid, is_deleted=False).first()
        if not question:
            return None

        subject = cls._related_or_none(question, 'subject')
        strategy = cls._related_or_none(question, 'strategy')
        fmt = question.format_question_content or {}
        user_answer = answer.user_answer or ''
        urls = list(answer.user_answer_urls or [])
        if urls:
            url_block = '\n'.join(str(u) for u in urls if u)
            user_answer = (
                f'{user_answer}\n{url_block}'.strip() if user_answer else url_block
            )

        return {
            # SubjectPrompt 使用 math；QGS 学科 id 仅作 APPSubjectMap 兜底
            'subject_id': getattr(subject, 'subject_id', '') or 'math',
            'core_course_code': round_obj.core_course_code or '',
            'strategy': {
                'strategy_name': getattr(strategy, 'strategy_name', '') or '',
                'strategy_description': (
                    getattr(strategy, 'strategy_description', '') or ''
                ),
            },
            'knowledge_points': list(
                QGSTextbookChapterKnowledge.objects.filter(
                    id__in=question.knowledge_list_new or [], is_deleted=False,
                ).values_list('name', flat=True)
            ),
            'question_content': cls._chat_question_content(question, fmt),
            'analysis': question.analysis or '',
            'user_answer': user_answer,
        }

    @staticmethod
    def _related_or_none(instance, field_name: str):
        try:
            return getattr(instance, field_name)
        except ObjectDoesNotExist:
            return None

    @staticmethod
    def _chat_question_content(question: QGSQuestion, fmt: dict) -> str:
        """按解析提示词既有格式拼题干、选项与正确答案。"""
        parts = []
        title = (fmt.get('title') or '') if isinstance(fmt, dict) else ''
        if title:
            parts.append(f'题干：{title}')
        choices = list((fmt or {}).get('choices') or [])
        if choices:
            parts.append('选项:')
            for index, choice in enumerate(choices):
                if isinstance(choice, dict):
                    key = choice.get('key') or ascii_uppercase[index]
                    text = choice.get('text', '')
                    parts.append(f'{key}. {text}')
                else:
                    parts.append(f'{ascii_uppercase[index]}. {choice}')
        answers = list((fmt or {}).get('choices_answer') or [])
        if answers:
            parts.append(f'答案:{"".join(str(a) for a in answers)}')
        elif question.question_type == QGSQuestion.Type.FILL_BLANK:
            blank = question.blank_answer or ''
            if blank:
                parts.append(f'答案:{blank}')
        return '\n'.join(parts)
