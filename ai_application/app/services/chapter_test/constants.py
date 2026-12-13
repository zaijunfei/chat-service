from django.db import models


class ChapterTestStage(models.TextChoices):
    FIRST_ROUND = 'first_round', '首轮摸底'  # 已废弃
    BASIC_TRAINING = 'basic_training', '基础'
    PROFICIENT_TRAINING = 'proficient_training', '熟练'
    MASTERY_TRAINING = 'mastery_training', '精通'
    COMPLETED_TRAINING = 'completed_training', '通关'

    @classmethod
    def get_mapping(cls) -> dict:
        return dict(cls.choices)
