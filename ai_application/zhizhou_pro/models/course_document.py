import uuid

from app.models import BaseModel
from django.db import models


class ZZCourseDocument(BaseModel):
    class ProcessStatus(models.TextChoices):
        not_start = 'not_start', '未开始'
        ing = 'ing', '进行中'
        success = 'success', '已完成'
        failed = 'failed', '异常待处理'

    class PublishStatus(models.TextChoices):
        not_publish = 'not_publish', '未发布'
        published = 'published', '已发布'
        off_shelf = 'off_shelf', '下架'
    
    class AuditStatus(models.TextChoices):
        normal = 'normal', '未提交审核'
        not_audit_publish = 'not_audit_publish', '待审核上架'
        not_audit_off_shelf = 'not_audit_off_shelf', '待审核下架'
        audit_publish_pass = 'audit_publish_pass', '审核上架通过'
        audit_publish_failed = 'audit_publish_failed', '审核上架不通过'
        audit_off_shelf_failed = 'audit_off_shelf_failed', '审核下架不通过'
        audit_off_shelf_pass = 'audit_off_shelf_pass', '审核下架通过'

    admin = models.ForeignKey('ZZAdmin', on_delete=models.CASCADE, db_constraint=False)
    course_sys = models.ForeignKey('ZZCourseSys', on_delete=models.CASCADE, db_constraint=False)
    file_url = models.TextField('文件地址', null=True)
    file_name = models.CharField('文件名称', max_length=255, blank=True)
    document_no = models.CharField('文档编号', max_length=100, unique=True)
    process_status = models.CharField(
        '文件处理状态', max_length=64, choices=ProcessStatus.choices)
    is_split_finished = models.BooleanField('是否完成分章', default=False)
    process_start_at = models.DateTimeField('开始处理时间', null=True)
    parse_start_at = models.DateTimeField('开始解析文档时间', null=True)
    process_finished_time = models.DateTimeField('处理完成时间', null=True)
    publish_status = models.CharField(
        '教材发布状态', max_length=64, choices=PublishStatus.choices)
    publish_time = models.DateTimeField('发布时间', null=True)
    audit_status = models.CharField(
        '教材审核状态',
        max_length=64,
        choices=AuditStatus.choices,
        default=AuditStatus.normal,
    )
    audit_time = models.DateTimeField('审核时间', null=True)
    audit_admin = models.ForeignKey(
        'ZZAdmin', related_name='audit_documents', on_delete=models.CASCADE, db_constraint=False, null=True)
    audit_result = models.TextField('审核结果', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '教材表'
        db_table = 'zz_pro_course_document'

    @classmethod
    def gen_document_no(cls) -> str:
        return str(uuid.uuid4())

    @property
    def process_status_for_front(self):
        # 未开始的默认处理为进行中
        if self.process_status == ZZCourseDocument.ProcessStatus.not_start:
            return ZZCourseDocument.ProcessStatus.ing
        return self.process_status


class ZZCourseDocumentChapter(BaseModel):
    document = models.ForeignKey('ZZCourseDocument', on_delete=models.CASCADE, db_constraint=False)
    title = models.CharField('标题', max_length=255, blank=True)
    level = models.PositiveSmallIntegerField('层级', default=1)
    sort = models.IntegerField('排序', default=0)
    parent = models.ForeignKey(
        'self', related_name='children', on_delete=models.CASCADE, db_constraint=False, null=True)
    root = models.ForeignKey(
        'self', related_name='root_children', on_delete=models.CASCADE, db_constraint=False, null=True)
    is_leaf = models.BooleanField('是否叶子节点', default=True)

    class Meta:
        verbose_name = verbose_name_plural = '课程文档目录表'
        db_table = 'zz_pro_course_document_chapter'
