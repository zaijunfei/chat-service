from app.models import BaseModel
from django.db import models


class ZZCourseSys(BaseModel):
    admin = models.ForeignKey('ZZAdmin', on_delete=models.CASCADE, db_constraint=False)
    name = models.CharField('名称', max_length=255, blank=True)
    # 一级学科，二级课程
    level = models.PositiveSmallIntegerField('层级', default=1)
    sort = models.IntegerField('排序', default=0)
    parent = models.ForeignKey(
        'self', related_name='children', on_delete=models.CASCADE, db_constraint=False, null=True)
    subject_type = models.CharField('学科类型', max_length=255, blank=True)
    is_maic_subject = models.BooleanField('是否为 MAIC 学科', default=False)
    class Meta:
        verbose_name = verbose_name_plural = '课程学科体系'
        db_table = 'zz_pro_course_sys'

    @property
    def full_name(self):
        if self.level == 1:
            return self.name
        else:
            return f'{self.parent.name}/{self.name}'
