from django.db import models


class OpenMaicVideoRecordingTask(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_PROCESSING = 'processing'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'

    ACTIVE_STATUSES = (STATUS_PENDING, STATUS_PROCESSING)
    TERMINAL_STATUSES = (STATUS_COMPLETED, STATUS_FAILED)

    STATUS_CHOICES = [
        (STATUS_PENDING, '等待处理'),
        (STATUS_PROCESSING, '处理中'),
        (STATUS_COMPLETED, '已完成'),
        (STATUS_FAILED, '失败'),
    ]

    course_id = models.CharField('课程 ID', max_length=32, db_index=True)
    generation_job_id = models.CharField(
        '课堂生成任务 ID',
        max_length=32,
        db_index=True,
    )
    knowledge_name = models.CharField('知识点名称', max_length=255)
    chapter_id = models.BigIntegerField('章节 ID')
    core_course_code = models.CharField('核心课程代码', max_length=64)
    classroom_version = models.IntegerField('课堂版本')
    upstream_task_id = models.CharField(
        '上游录制任务 ID',
        max_length=64,
        blank=True,
        db_index=True,
    )
    status = models.CharField(
        '录制状态',
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    progress = models.PositiveSmallIntegerField('整体进度', default=0)
    error = models.TextField('错误信息', blank=True)
    last_poll_error = models.TextField('最近轮询错误', blank=True)
    request_payload = models.JSONField('录制请求快照', default=dict)
    upstream_status_payload = models.JSONField('上游状态快照', default=dict)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)
    submitted_at = models.DateTimeField('提交时间', null=True, blank=True)
    last_polled_at = models.DateTimeField('最近轮询时间', null=True, blank=True)
    completed_at = models.DateTimeField('完成时间', null=True, blank=True)

    class Meta:
        db_table = 'openmaic_video_recording_tasks'
        ordering = ['-id']
        verbose_name = 'OpenMAIC 课堂视频录制任务'
        verbose_name_plural = 'OpenMAIC 课堂视频录制任务'
        indexes = [
            models.Index(
                fields=['course_id', 'status'],
                name='idx_omvrt_course_status',
            ),
            models.Index(
                fields=['status', 'last_polled_at'],
                name='idx_omvrt_status_poll',
            ),
            models.Index(
                fields=['upstream_task_id'],
                name='idx_omvrt_upstream',
            ),
        ]

    def __str__(self):
        return (
            f'OpenMaicVideoRecordingTask course={self.course_id} '
            f'status={self.status}'
        )


class OpenMaicKnowledgeVideoBinding(models.Model):
    core_course_code = models.CharField('核心课程代码', max_length=64)
    chapter_id = models.BigIntegerField('章节 ID')
    knowledge_name = models.CharField('知识点名称', max_length=255)
    current_task = models.ForeignKey(
        OpenMaicVideoRecordingTask,
        verbose_name='当前成功录制任务',
        related_name='current_knowledge_bindings',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_constraint=False,
    )
    pending_task = models.ForeignKey(
        OpenMaicVideoRecordingTask,
        verbose_name='待加密录制任务',
        related_name='pending_knowledge_bindings',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_constraint=False,
    )
    recorded_classroom_version = models.IntegerField(
        '已录制课堂版本',
        default=0,
    )
    is_encrypted = models.BooleanField(
        '是否已加密',
        default=False,
        db_index=True,
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        db_table = 'openmaic_knowledge_video_bindings'
        ordering = ['-id']
        verbose_name = 'OpenMAIC 知识点视频绑定'
        verbose_name_plural = 'OpenMAIC 知识点视频绑定'
        constraints = [
            models.UniqueConstraint(
                fields=[
                    'core_course_code',
                    'chapter_id',
                    'knowledge_name',
                ],
                name='uniq_omvkb_knowledge',
            ),
        ]

    def __str__(self):
        return (
            f'OpenMaicKnowledgeVideoBinding course={self.core_course_code} '
            f'chapter={self.chapter_id} knowledge={self.knowledge_name}'
        )
