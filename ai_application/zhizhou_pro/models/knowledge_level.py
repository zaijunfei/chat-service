from django.db import models

from app.models import BaseModel


class ZZKnowledgeLevelOne(BaseModel):

    core_course_code = models.CharField('核心课code', max_length=128, db_index=True)
    core_course_name = models.CharField('核心课名称', max_length=128, blank=True, default='')
    name = models.CharField('一级知识块名称', max_length=128)
    sort = models.IntegerField('排序', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '知识点一级表'
        db_table = 'zz_pro_kg_level_one'
        constraints = [
            models.UniqueConstraint(
                fields=['core_course_code', 'name'],
                condition=models.Q(is_deleted=False),
                name='uniq_kg_level_one_course_name_active',
            ),
        ]
        indexes = [
            models.Index(
                fields=['core_course_code', 'sort', 'id'],
                name='idx_kg_level_one_course_sort',
            ),
        ]

    def __str__(self):
        return f'{self.core_course_code}/{self.name}'


class ZZKnowledgeLevelTwo(BaseModel):

    level_one = models.ForeignKey(
        ZZKnowledgeLevelOne,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='level_two_items',
        verbose_name='一级知识块',
    )
    core_course_code = models.CharField('核心课code', max_length=128, db_index=True)
    core_course_name = models.CharField('核心课名称', max_length=128, blank=True, default='')
    name = models.CharField('二级知识块名称', max_length=128)
    sort = models.IntegerField('排序', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '知识点二级表'
        db_table = 'zz_pro_kg_level_two'
        constraints = [
            models.UniqueConstraint(
                fields=['level_one', 'name'],
                condition=models.Q(is_deleted=False),
                name='uniq_kg_level_two_parent_name_active',
            ),
        ]
        indexes = [
            models.Index(
                fields=['core_course_code', 'sort', 'id'],
                name='idx_kg_level_two_course_sort',
            ),
            models.Index(
                fields=['level_one', 'sort', 'id'],
                name='idx_kg_level_two_parent_sort',
            ),
        ]

    def __str__(self):
        return f'{self.core_course_code}/{self.level_one_id}/{self.name}'
