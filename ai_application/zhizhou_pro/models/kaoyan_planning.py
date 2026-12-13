from django.db import models

from app.models import BaseModel


class ZZUserKaoyanPlanningTarget(BaseModel):
    """用户考研规划目标，每个目标院校+专业+院系一行。"""

    user = models.ForeignKey(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='kaoyan_planning_targets',
    )
    extract_task = models.ForeignKey(
        'ZZAgentTask',
        on_delete=models.SET_NULL,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='kaoyan_planning_targets',
    )
    school = models.CharField('目标院校', max_length=200)
    major = models.CharField('目标专业', max_length=200)
    major_code = models.CharField('专业代码', max_length=100, default='', blank=True)
    department_code = models.CharField('院系代码', max_length=100, default='', blank=True)
    first_category_code = models.CharField('一级门类代码', max_length=100, default='', blank=True)
    second_category_code = models.CharField('二级门类代码', max_length=100, default='', blank=True)
    is_intent_school = models.BooleanField('是否意向院校', default=False)
    is_target_school = models.BooleanField('是否目标院校', default=False)
    is_updated = models.BooleanField('是否已更新', default=False)

    class Meta:
        verbose_name = verbose_name_plural = '用户考研规划目标'
        db_table = 'zz_pro_user_kaoyan_planning_target'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'school', 'major', 'department_code'],
                condition=models.Q(is_deleted=False),
                name='uniq_zz_pro_kaoyan_target_user_school_major_dept',
            ),
        ]


class ZZUserKaoyanPlanningGoal(BaseModel):
    """小程序 OpenClaw 考研规划中用户当前确认的目标院校与专业。"""

    user = models.OneToOneField(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='kaoyan_planning_goal',
    )
    school = models.CharField('目标院校', max_length=200)
    major = models.CharField('目标专业', max_length=200)
    department = models.CharField('目标院系', max_length=200, default='', blank=True)
    school_code = models.CharField('院校代码', max_length=100)
    major_code = models.CharField('专业代码', max_length=100)
    department_code = models.CharField('院系代码', max_length=100, default='', blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '用户考研规划目标院校专业'
        db_table = 'zz_pro_user_kaoyan_planning_goal'
