"""一级知识块练习：事务外选题，user → cycle → round 短事务提交。"""

from string import ascii_uppercase

from django.core.exceptions import ObjectDoesNotExist

from app.models.qgs_webapp import QGSQuestion, QGSTextbookChapterKnowledge

from zhizhou_pro.models.knowledge_block_practice import ZZKBPracticeRoundQuestion, ZZKBPracticeAnswer
from zhizhou_pro.models.user import ZZUser


class KnowledgeBlockPracticeService:
    MAX_RETRIES = 3

    @classmethod
    def chat_practice_context(cls, *, mp_user_id: str, round_question_id: str) -> dict | None:
        """单题解析上下文：按本轮明细 id 取冻结快照与作答，供答疑注入提示词。

        明细 id 唯一对应「某一轮的某一题」，不需要按题目跨轮次猜答案。
        解析入口只在交卷后出现，明细存在即应有作答；查不到作答时降级为 None，
        与其它刷题解析分支保持一致。
        """
        round_question_id = str(round_question_id or '')
        if not mp_user_id or not round_question_id.isdigit():
            return None
        user = ZZUser.objects.filter(
            mp_user_id=str(mp_user_id), is_deleted=False,
        ).exclude(mp_user_id='').first()
        if not user:
            return None

        detail = ZZKBPracticeRoundQuestion.objects.filter(
            pk=int(round_question_id), round__cycle__user_id=user.pk, is_deleted=False,
        ).select_related('round').first()
        if not detail:
            return None

        question = QGSQuestion.objects.filter(id=detail.qgs_question_id).first()
        if not question:
            return None

        answer = ZZKBPracticeAnswer.objects.filter(
            round_id=detail.round_id, qgs_question_id=detail.qgs_question_id,
        ).first()
        if not answer:
            return None

        # 题库外键均 db_constraint=False，单行缺失不能让整段上下文消失，故降级为空字段。
        subject = cls._related_or_none(question, 'subject')
        strategy = cls._related_or_none(question, 'strategy')
        snapshot = detail.question_snapshot or {}
        return {
            'subject_id': getattr(subject, 'subject_id', '') or '',
            'core_course_code': detail.round.core_course_code,
            'strategy': {
                'strategy_name': getattr(strategy, 'strategy_name', '') or '',
                'strategy_description': getattr(strategy, 'strategy_description', '') or '',
            },
            'knowledge_points': list(
                QGSTextbookChapterKnowledge.objects.filter(
                    id__in=question.knowledge_list_new or [], is_deleted=False,
                ).values_list('name', flat=True)
            ),
            'question_content': cls._chat_question_content(snapshot),
            'analysis': snapshot.get('question_analysis') or question.analysis or '',
            'user_answer': answer.user_answer or '',
        }

    @staticmethod
    def _related_or_none(instance, field_name: str):
        """取外键目标；目标行缺失时（外键无数据库约束）返回 None 而不是抛异常。"""
        try:
            return getattr(instance, field_name)
        except ObjectDoesNotExist:
            return None

    @staticmethod
    def _chat_question_content(snapshot: dict) -> str:
        """按解析提示词既有格式拼题干、选项与正确答案，与章节解析保持一致。"""
        parts = []
        title = snapshot.get('question_content') or ''
        if title:
            parts.append(f'题干：{title}')
        choices = snapshot.get('choices') or []
        if choices:
            parts.append('选项:')
            for index, choice in enumerate(choices):
                parts.append(f'{ascii_uppercase[index]}. {choice}')
        answers = snapshot.get('choice_answer') or []
        if isinstance(answers, str):
            answers = [answers]
        if answers:
            parts.append(f'答案:{"".join(answers)}')
        return '\n'.join(parts)
