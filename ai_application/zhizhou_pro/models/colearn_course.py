from app.models import BaseModel
from django.db import models
import uuid


class ColearnCourseRecord(BaseModel):
    """课程总表"""

    class CourseType(models.TextChoices):
        video = 'video', '视频类'
        text = 'text', '文本类'

    class PublishStatus(models.TextChoices):
        not_publish = 'not_publish', '未发布'
        published = 'published', '已发布'
        off_shelf = 'off_shelf', '下架'

    course_sys_lv1 = models.ForeignKey('ZZCourseSys', on_delete=models.CASCADE, db_constraint=False)
    course_type = models.CharField('课程类型', max_length=32, choices=CourseType.choices)
    course_name = models.CharField('课程名称', max_length=255, blank=True)
    publish_status = models.CharField(
        '发布状态', max_length=64, choices=PublishStatus.choices, default=PublishStatus.not_publish)
    # 视频类为视频开始处理时间，文本类为课程上传时间
    upload_time = models.DateTimeField('上传时间', null=True)
    course_no = models.CharField('课程编号', max_length=255, blank=True)

    class Meta:
        verbose_name = 'Colearn 课程总表'
        verbose_name_plural = verbose_name
        db_table = 'zz_pro_colearn_course_record'

    @classmethod
    def gen_course_no(cls) -> str:
        return str(uuid.uuid4())


class ColearnCourse(BaseModel):
    """课程表（不区分课程类型）。"""

    class PublishStatus(models.TextChoices):
        not_publish = 'not_publish', '未发布'
        published = 'published', '已发布'
        off_shelf = 'off_shelf', '下架'

    course_sys_lv1 = models.ForeignKey(
        'ZZCourseSys', on_delete=models.CASCADE, db_constraint=False,
    )
    course_name = models.CharField('课程名称', max_length=255, blank=True)
    core_course_code = models.CharField('核心课程编码', max_length=32, blank=True, default='')
    is_video = models.BooleanField('是否支持视频', default=True)
    is_exercise = models.BooleanField('是否支持练习', default=True)
    is_chat = models.BooleanField('是否支持对话', default=True)
    publish_status = models.CharField(
        '发布状态', max_length=64,
        choices=PublishStatus.choices,
        default=PublishStatus.not_publish,
    )
    # 课程上传时间
    upload_time = models.DateTimeField('上传时间', null=True)
    course_no = models.CharField('课程编号', max_length=255, blank=True)

    class Meta:
        verbose_name = 'Colearn 课程表'
        verbose_name_plural = verbose_name
        db_table = 'zz_pro_colearn_course'

    @classmethod
    def gen_course_no(cls) -> str:
        return str(uuid.uuid4())
