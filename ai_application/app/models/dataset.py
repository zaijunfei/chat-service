from functools import cached_property

from django.db import models

from ._base import BaseModel


class Dataset(BaseModel):
    account = models.ForeignKey('app.Account', on_delete=models.CASCADE, db_constraint=False)
    dataset_no = models.CharField('资料库编号', max_length=36, unique=True)
    name = models.CharField('资料库名称', max_length=100, blank=True)
    description = models.TextField('资料库描述', blank=True)
    index_struct = models.JSONField('索引结构', null=True)
    embedding_model_provider = models.CharField('嵌入模型提供方', max_length=100, blank=True)
    embedding_model = models.CharField('嵌入模型', max_length=100, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '资料库'
        db_table = 'ai_dataset'

    @staticmethod
    def gen_collection_name_by_id(dataset) -> str:
        normalized_dataset_id = str(dataset.id)
        return f'vector_index_node_{normalized_dataset_id}'

    @cached_property
    def available_document_count(self):
        return self.datasetdocument_set.filter(is_deleted=False, indexing_status='completed').count()

    @cached_property
    def available_segment_count(self):
        return self.documentsegment_set.filter(is_deleted=False, status='completed').count()

    @property
    def latest_process_rule(self):
        return self.datasetprocessrule_set.filter(is_deleted=False).order_by('-id').first()
