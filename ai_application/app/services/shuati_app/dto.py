from django_ext.base_dto_model import MyBaseModel


class QuestionScoreRule(MyBaseModel):
    question_type: int
    difficulty: int
    score: float
