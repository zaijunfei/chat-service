from django.db import models


class QGSQuestionSource(models.IntegerChoices):
    KG_MULTI = 1, '知识点批量命题'
    KG_SINGLE = 2, '知识点单独命题'
    YANTU_IMPORT = 3, '研途题库导入'