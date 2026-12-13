from pydantic import Field

from django_ext.base_dto_model import MyBaseModel


class AIPracticeSubjectiveAnswerDto(MyBaseModel):
    images: list[str] = Field(default=[])
    text: str = ''
