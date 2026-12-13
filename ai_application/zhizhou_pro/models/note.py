from app.models import BaseModel
from django.db import models


class ZZNoteChapter(BaseModel):
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    preset_course = models.ForeignKey('ZZPresetCourse', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)
    subject_id = models.CharField('科目id', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    name = models.CharField('章节标题', max_length=128, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '笔记章节表'
        db_table = 'zz_pro_note_chapter'


class ZZNoteKnowledge(BaseModel):
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    chapter = models.ForeignKey('ZZNoteChapter', on_delete=models.CASCADE, db_constraint=False)
    subject_id = models.CharField('科目id', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    name = models.CharField('知识点名称', max_length=128, blank=True)
    qgs_knowledge_id = models.IntegerField('关联QGS知识点ID', null=True, blank=True, db_index=True)
    level_one = models.ForeignKey(
        'ZZKnowledgeLevelOne',
        on_delete=models.SET_NULL,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='note_knowledges',
        verbose_name='一级知识块',
    )
    level_two = models.ForeignKey(
        'ZZKnowledgeLevelTwo',
        on_delete=models.SET_NULL,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='note_knowledges',
        verbose_name='二级知识块',
    )
    has_father_node = models.BooleanField('是否有父节点', default=False)

    class Meta:
        verbose_name = verbose_name_plural = '笔记知识点表'
        db_table = 'zz_pro_note_knowledge'


class ZZNote(BaseModel):
    class Source(models.IntegerChoices):
        QA_SUMMARY = 1, '答疑总结'
        SUBMIT = 2, '答疑上传'

    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    knowledge = models.ForeignKey('ZZNoteKnowledge', on_delete=models.CASCADE, db_constraint=False)
    subject_id = models.CharField('科目id', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    note_source = models.IntegerField(
        '笔记来源', choices=Source.choices, default=Source.QA_SUMMARY)
    content = models.TextField('笔记内容', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '笔记表'
        db_table = 'zz_pro_note'


class ZZNoteKnowledgeRelation(BaseModel):

    user = models.ForeignKey("ZZUser",on_delete=models.CASCADE,db_constraint=False)
    chapter = models.ForeignKey("ZZNoteChapter",on_delete=models.CASCADE,db_constraint=False)
    parent_knowledge = models.ForeignKey("ZZNoteKnowledge",related_name="child_relations",on_delete=models.CASCADE)
    child_knowledge = models.ForeignKey("ZZNoteKnowledge",related_name="parent_relations",on_delete=models.CASCADE)

    class Meta:
        verbose_name = verbose_name_plural = '笔记知识点关系表'
        db_table = 'zz_pro_note_knowledge_relation'
        constraints = [
            models.UniqueConstraint(
                fields=["child_knowledge"],
                name="unique_child_parent"
            )
        ]

        indexes = [
            models.Index(fields=["parent_knowledge"]),
            models.Index(fields=["child_knowledge"]),
        ]