from app.models.dayiapp import SysSensitive


class SensitiveWord:

    def __init__(self):
        self.sensitive_words = self._init_sensitive_words2()

    def _init_sensitive_words2(self):
        qs = SysSensitive.objects.filter(is_deleted=False)
        # 获取分类敏感词
        sq_words = []  # 色情/暴力敏感词
        zz_words = []  # 政治敏感词
        zj_words = []  # 宗教敏感词
        for ss in qs:
            if ss.mold == 'sq':
                sq_words = ss.get_sensitive_words()
            elif ss.mold == 'zz':
                zz_words = ss.get_sensitive_words()
            elif ss.mold == 'zj':
                zj_words = ss.get_sensitive_words()

        return [
            {
                'words': sq_words,
                'tips': '温馨提示：请保持交流内容的健康与文明，避免任何涉及色情或暴力的内容。',
            },
            {
                'words': zj_words,
                'tips': '请注意：为尊重不同的宗教信仰，请避免使用可能引发争议或误解的词汇。',
            },
            {
                'words': zz_words,
                'tips': '特别提示：为保持平台的非政治性，请不要发表有关政治立场的观点。',
            }
        ]
