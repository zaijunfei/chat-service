from app.models import BaseModel
from django.db import models
from pypinyin import pinyin, Style

def generate_core_course_code(name: str) -> str:
    """根据学科名称生成编码，规则：CC_ + 每个汉字拼音首字母大写"""
    initials = ''.join(
        p[0][0].upper() for p in pinyin(name, style=Style.FIRST_LETTER) if p[0].isalpha()
    )
    return f'CC_{initials}'

class ZZPresetCourse(BaseModel):

    subject_id = models.CharField('科目id', max_length=128, blank=True)
    subject_name = models.CharField('科目名称', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    core_course_name = models.CharField('核心课名称', max_length=128, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '预置学科表'
        db_table = 'zz_pro_preset_course'

    def __str__(self):
        return self.core_course_name


class ZZPresetChapter(BaseModel):
    course = models.ForeignKey(
        ZZPresetCourse, on_delete=models.CASCADE,
        db_constraint=False, related_name='chapters'
    )
    name = models.CharField('章节名称', max_length=128)
    sort = models.IntegerField('排序', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '预置章节表'
        db_table = 'zz_pro_preset_chapter'
        # unique_together = [('course', 'name')]

    def __str__(self):
        return f'{self.course.core_course_name}/{self.name}'


class ZZPresetKnowledgePoint(BaseModel):
    course = models.ForeignKey(
        ZZPresetCourse, on_delete=models.CASCADE,
        db_constraint=False, related_name='knowledge_points'
    )
    chapter = models.ForeignKey(
        ZZPresetChapter, on_delete=models.CASCADE,
        db_constraint=False, related_name='knowledge_points',
        null=True, blank=True
    )
    name = models.CharField('知识点名称', max_length=200)
    qgs_knowledge_id = models.IntegerField('关联QGS知识点ID', null=True, blank=True, db_index=True)
    sort = models.IntegerField('排序', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '预置知识点表'
        db_table = 'zz_pro_preset_knowledge_point'

    def __str__(self):
        return f'{self.course.core_course_name}/{self.name}'
