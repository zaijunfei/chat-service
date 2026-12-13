from django_ext.exceptions import InternalException


class ParameterError(InternalException):
    code = '41001'


class ConversationNotFoundError(InternalException):
    code = '43001'


class ConversationFinishedError(InternalException):
    code = '43002'


class MessageNotFoundError(InternalException):
    code = '44001'
