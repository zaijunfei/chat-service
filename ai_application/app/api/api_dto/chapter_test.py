from pydantic import Field
from django_ext.base_dto_model import MyBaseModel


class FormatQuestionContentDto(MyBaseModel):
    type: int
    title: str
    choices: list[str | int] = Field(default=[])
    choices_answer: list[str] = Field(default=[])
