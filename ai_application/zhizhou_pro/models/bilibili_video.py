import uuid

from app.models import BaseModel
from django.db import models
from zhizhou_pro.intent_config import CORE_COURSE_NAME_CODE_MAP


class BilibiliVideoRecord(BaseModel):
    """B站视频上传记录表"""
    class ProcessStatus(models.TextChoices):
        not_start = 'not_start', '未开始'
        ing = 'ing', '进行中'
        success = 'success', '已完成'
        failed = 'failed', '异常待处理'

    class PublishStatus(models.TextChoices):
        not_publish = 'not_publish', '未发布'
        published = 'published', '已发布'
        off_shelf = 'off_shelf', '下架'

    subject_id = models.CharField('学科id', max_length=32, null=True)
    subject_name = models.CharField('学科id', max_length=32, null=True)
    admin = models.ForeignKey('ZZAdmin', on_delete=models.CASCADE, db_constraint=False)
    course_sys_lv1 = models.ForeignKey('ZZCourseSys', on_delete=models.CASCADE, db_constraint=False)
    video_url = models.TextField('B站视频地址', blank=True)
    video_name = models.CharField('视频名称', max_length=255, blank=True)
    video_no = models.CharField('视频编号', max_length=100, unique=True)
    process_status = models.CharField(
        '文件处理状态', max_length=64, choices=ProcessStatus.choices)
    process_start_at = models.DateTimeField('开始处理时间', null=True)
    is_get_video_finished = models.BooleanField('是否完成提取视频', default=False)
    parse_start_at = models.DateTimeField('开始解析视频时间', null=True)
    process_finished_time = models.DateTimeField('处理完成时间', null=True)
    publish_status = models.CharField(
        '教材发布状态', max_length=64, choices=PublishStatus.choices)
    publish_time = models.DateTimeField('发布时间', null=True)
    fail_reason = models.TextField('失败原因', null=True)
    course = models.ForeignKey('ColearnCourseRecord', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)

    class Meta:
        verbose_name = 'B站视频上传记录'
        verbose_name_plural = verbose_name
        db_table = 'zz_pro_bilibili_video_record'

    @classmethod
    def gen_video_no(cls) -> str:
        return str(uuid.uuid4())


class BilibiliCollection(BaseModel):
    """B站课程合集表"""

    collection_id = models.BigIntegerField('合集collection_id', db_index=True)
    title = models.CharField('合集标题', max_length=512)
    record = models.ForeignKey(
        BilibiliVideoRecord, on_delete=models.CASCADE, db_constraint=False
    )

    class Meta:
        verbose_name = 'B站课程合集'
        verbose_name_plural = verbose_name
        db_table = 'zz_pro_bilibili_collection'


class BilibiliVideo(BaseModel):
    """
    B站视频表
    b_level=1 : B站一级视频标题（episode）
    b_level=2 : B站分P二级视频（page）
    level: 业务层级（当前与原 b_level 规则一致，单P场景唯一节点记为 1）
    """

    class Level(models.IntegerChoices):
        EPISODE = 1, '一级视频标题'
        PAGE = 2, '分P二级视频'

    SUBJECT_ID_408 = "TcT7x2dUZfG7BPyAeRNGFM"
    SUBJECT_NAME_408 = "408计算机"
    SUBJECT_ID_MATH = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    SUBJECT_NAME_MATH = "考研数学"
    CORE_COURSE_MATCH_ORDER = (
        "数据结构",
        "操作系统",
        "计算机网络",
        "计算机组成原理",
    )
    MATH_CORE_COURSE_MATCH_ORDER = (
        "高等数学（微积分）",
        "线性代数",
        "概率论与数理统计",
    )
    SUBJECT_MATCH_KEYWORDS = (
        "408",
        "计算机",
    )

    record = models.ForeignKey(
        BilibiliVideoRecord, on_delete=models.CASCADE, db_constraint=False
    )
    collection = models.ForeignKey(
        BilibiliCollection, on_delete=models.CASCADE, db_constraint=False,
        related_name='videos', null=True, blank=True,
    )
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, db_constraint=False,
        related_name='pages', null=True, blank=True,
    )
    has_video = models.BooleanField('是否有视频', default=True)
    level = models.IntegerField('层级', default=1)
    b_level = models.IntegerField('B站层级', choices=Level.choices, default=Level.EPISODE)
    bvid = models.CharField('BV号', max_length=64, db_index=True)
    cid = models.BigIntegerField('cid', null=True, blank=True, db_index=True)
    title = models.CharField('标题', max_length=512)
    page_no = models.IntegerField('分P序号', null=True, blank=True)
    duration = models.IntegerField('时长(秒)', null=True, blank=True)

    subject_id = models.CharField('学科id', max_length=64, null=True)
    subject_name = models.CharField('学科名称', max_length=64, null=True)
    core_course_code = models.CharField('核心课code', max_length=64, null=True)
    core_course_name = models.CharField('核心课名称', max_length=64, null=True)

    @classmethod
    def infer_subject_course_by_title(cls, title: str, level: int) -> dict:
        """
        仅当 level=1 时，根据标题提取学科与核心课信息：
        - 若命中 408/计算机，先回填 subject
        - 再尝试匹配唯一核心课：数据结构 / 操作系统 / 计算机网络 / 计算机组成原理
        """
        if level != cls.Level.EPISODE:
            return {}

        title_text = title or ""
        result = {}

        for keyword in cls.SUBJECT_MATCH_KEYWORDS:
            if keyword in title_text:
                result.update({
                    "subject_id": cls.SUBJECT_ID_408,
                    "subject_name": cls.SUBJECT_NAME_408,
                })
                break

        # 按固定优先级匹配，命中后立即返回，只提取一个核心课
        for course_name in cls.CORE_COURSE_MATCH_ORDER:
            if course_name in title_text:
                result.update({
                    "subject_id": cls.SUBJECT_ID_408,
                    "subject_name": cls.SUBJECT_NAME_408,
                    "core_course_name": course_name,
                    "core_course_code": CORE_COURSE_NAME_CODE_MAP.get(course_name, ""),
                })
                break
        return result

    class Meta:
        verbose_name = 'B站视频'
        verbose_name_plural = verbose_name
        db_table = 'zz_pro_bilibili_video'
        unique_together = (('record', 'bvid', 'cid', 'level'),)
