import json
import logging
import queue
import threading
import time
from typing import Generator

from django.conf import settings
from django.http import StreamingHttpResponse
from rest_framework.response import Response

from django_ext.exceptions import error_code

logger = logging.getLogger(__name__)

_SENTINEL = object()
_HEARTBEAT_INTERVAL = 5  # 心跳间隔（秒）


def res_msg(code, data=None, msg=None, detail=None, internal_err=None):
    result = {
        'code': int(code),
        'msg': msg if msg else error_code.get(str(code), '系统错误'),
    }
    if data is not None:
        result['data'] = data
    if detail is not None:
        result['detail'] = detail

    if internal_err is not None and getattr(settings, 'ENVIRONMENT', 0) != 2:
        result['internal_err'] = internal_err

    return result


def make_response(data=None, **kwargs):
    data = res_msg(0, data=data)

    response = Response(data=data, **kwargs)
    return response


def make_heartbeat_stream_response(response: Generator):
    stream_response = StreamingHttpResponse(
        _heartbeat_stream_wrapper(response),
        content_type='text/event-stream; charset=utf-8',
    )
    stream_response['Cache-Control'] = 'no-cache'
    return stream_response


def _heartbeat_stream_wrapper(
        generator: Generator,
        interval: int = _HEARTBEAT_INTERVAL,
) -> Generator:
    """
    包装流式 generator，在无数据期间每隔 interval 秒发送 SSE 心跳注释，
    防止客户端/网关因长时间无数据而断开连接。
    """
    q: queue.Queue = queue.Queue()

    def _consume():
        try:
            for chunk in generator:
                q.put(chunk)
        except Exception as e:
            q.put(e)
        finally:
            q.put(_SENTINEL)

    thread = threading.Thread(target=_consume, daemon=True)
    thread.start()

    while True:
        try:
            item = q.get(timeout=interval)
        except queue.Empty:
            # 超时未收到数据，发送心跳保活
            # yield ': heartbeat\n\n'
            hb_chunk_str = json.dumps({
                "event": "heartbeat",
                "created_at": int(time.time()),
            })
            yield f'data: {hb_chunk_str}\n\n'
            continue

        if item is _SENTINEL:
            break
        if isinstance(item, Exception):
            logger.error(f'stream heartbeat wrapper caught error: {item}')
            break

        yield item
