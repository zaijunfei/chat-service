"""知识点三级结构相关常量（408 + 考研数学）。"""

COURSE_CODES_408 = (
    'CC_SJJG',
    'CC_JSXW',
    'CC_JSZZYL',
    'CC_CZXT',
)

COURSE_CODES_MATH = (
    'CC_GDSX',
    'CC_XDDS',
    'CC_GLYSLS',
)

COURSE_CODES_WITH_LEVELS = COURSE_CODES_408 + COURSE_CODES_MATH

COURSE_NAME_BY_CODE_408 = {
    'CC_SJJG': '数据结构',
    'CC_JSXW': '计算机网络',
    'CC_JSZZYL': '计算机组成原理',
    'CC_CZXT': '操作系统',
}

COURSE_NAME_BY_CODE_MATH = {
    'CC_GDSX': '高等数学（微积分）',
    'CC_XDDS': '线性代数',
    'CC_GLYSLS': '概率论与数理统计',
}

COURSE_NAME_BY_CODE = {
    **COURSE_NAME_BY_CODE_408,
    **COURSE_NAME_BY_CODE_MATH,
}
