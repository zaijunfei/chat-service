from django.utils.functional import lazy

from django_ext.msg_code import tips


class ErrorCode(object):
    pass


def _lazy_new(default):
    if hasattr(ErrorCode, '_instance'):
        return getattr(ErrorCode, '_instance')

    errors = default
    setattr(ErrorCode, '_instance', errors)
    return errors


lazy_func = lazy(_lazy_new, dict)

error_code = lazy_func(tips)
