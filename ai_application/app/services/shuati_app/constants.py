from django.db import models


class QuestionType(models.IntegerChoices):
    SINGLE = 0, '单选题'
    MULTIPLE = 1, '多选题'
    SUBJECTIVE = 2, '主观题'
    MATERIAL = 3, '材料题'
    SHARE_TITLE = 4, '共享题干题'
    SHARE_OPTION = 5, '共享选项题'
    FILL_BLANK = 6, '填空题'


class LearningStage(models.TextChoices):
    MODI = 'modi', '摸底测试'
    BASIC = 'basic', '基础巩固'
    BASIC_IMPROVE_L = 'basic_improve_l', '基础提升_初级'
    BASIC_IMPROVE_M = 'basic_improve_m', '基础提升_中级'
    BASIC_IMPROVE_H = 'basic_improve_h', '基础提升_高级'
    CORE_BASIC = 'core_basic', '核心基础'
    CORE_IMPROVE_L = 'core_improve_l', '核心提升_初级'
    CORE_IMPROVE_M = 'core_improve_m', '核心提升_中级'
    CORE_IMPROVE_H = 'core_improve_h', '核心提升_高级'
    CORE_IMPROVE = 'core_improve', '核心提高'
