import logging
from functools import wraps

logger = logging.getLogger(__name__)


def catch_error(default_valve: any = None):
    def dec(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            try:
                response = func(*args, **kwargs)
                return response
            except Exception as e:
                logger.exception(e)
                return default_valve
        return wrapper
    return dec
