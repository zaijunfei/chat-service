from django_ext.base_dto_model import MyBaseModel


class UserDetailDto(MyBaseModel):
    uuid: str
    mobile: str
    realname: str
    nickname: str
    sex: int
    id: int
    num: str
