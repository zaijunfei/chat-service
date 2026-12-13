from app.services.shuati_app.constants import QuestionType
from app.services.shuati_app.dto import QuestionScoreRule

question_score_rules = [
    QuestionScoreRule(question_type=QuestionType.SINGLE.value, difficulty=1, score=1),
    QuestionScoreRule(question_type=QuestionType.SINGLE.value, difficulty=2, score=1.2),
    QuestionScoreRule(question_type=QuestionType.SINGLE.value, difficulty=3, score=1.5),
    QuestionScoreRule(question_type=QuestionType.SINGLE.value, difficulty=4, score=1.8),
    QuestionScoreRule(question_type=QuestionType.SINGLE.value, difficulty=5, score=1.8),
    QuestionScoreRule(question_type=QuestionType.SUBJECTIVE.value, difficulty=1, score=1.2),
    QuestionScoreRule(question_type=QuestionType.SUBJECTIVE.value, difficulty=2, score=1.5),
    QuestionScoreRule(question_type=QuestionType.SUBJECTIVE.value, difficulty=3, score=1.8),
    QuestionScoreRule(question_type=QuestionType.SUBJECTIVE.value, difficulty=4, score=1.8),
    QuestionScoreRule(question_type=QuestionType.SUBJECTIVE.value, difficulty=5, score=1.8),
]
