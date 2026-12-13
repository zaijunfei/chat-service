import json
import logging
import re
from django.utils.functional import cached_property

from django.http import HttpRequest
import opentracing
from opentracing import logs
from opentracing.ext import tags
from django.conf import settings
from django.urls import reverse, resolve
from django.urls.resolvers import ResolverMatch
from jaeger_client import Config, Span, codecs
from jaeger_client.constants import TRACE_ID_HEADER
import os
from threading import local
# from ttl import register_local

logger = logging.getLogger(__name__)


class TracingLocal(local):
    def __init__(self):
        self.trace_id = None


tracing = TracingLocal()  # 线程变量

ENVIRONMENT = int(os.environ.get('ENVIRONMENT', 0))

DEFAULT_TRACER_CONFIG = {
    'sampler': {
        'type': 'const',
        'param': 1,
    },
    'local_agent': {
        'reporting_host': 'jaeger-svc.jaeger',
        'reporting_port': '5775',
    },
    'logging': False,
}

TRACER_CONFIG = settings.TRACER_CONFIG if hasattr(settings, 'TRACER_CONFIG') else DEFAULT_TRACER_CONFIG

TRACER_SERVICE_NAME = settings.TRACER_SERVICE_NAME if hasattr(settings, 'TRACER_SERVICE_NAME') else settings.WSGI_APPLICATION.split(".")[0]

def initialize_jaeger():
    config = Config(config=TRACER_CONFIG, service_name=TRACER_SERVICE_NAME, validate=True)
    config.initialize_tracer()  # sets opentracing.tracer global

try:
    # use uwsgi
    from uwsgidecorators import postfork
    @postfork
    def post_fork_initialize_jaeger():
        initialize_jaeger()

    def get_tracer():
        return opentracing.tracer
except ImportError:
    # use gunicorn etc.
    def get_tracer():
        initialize_jaeger()
        return opentracing.tracer


class DjangoJaegerMiddleware:

    def __init__(self, get_response):
        '''
        @description: 初始化函数
        @param get_response: 获取请求传入下一个middleware
        @return:
        '''
        self.get_response = get_response

    @cached_property
    def tracer(self):
        return get_tracer()


    def __call__(self, request:HttpRequest):
        '''
        @description: 处理所有请求
        @param request: 所有请求
        @return:
        '''
        # 静态文件不处理jaejer
        path = request.path
        if path.startswith('/static'):
            return self.get_response(request)

        # 生成上下文
        span_ctx = None
        headers = self.trip_headers(request=request)
        try:
            span_ctx = self.tracer.extract(opentracing.Format.HTTP_HEADERS, headers)
        except Exception:
            logger.exception("failed to extract parent context, headers: {}, tracer: {}".format(headers, self.tracer))
        span_tags = {
            tags.SPAN_KIND: tags.SPAN_KIND_RPC_SERVER,
            tags.HTTP_METHOD: request.method,
            tags.HTTP_URL: request.get_full_path()
        }

        # 生成span
        name = self.gen_span_name(request)
        start_span = None
        try:
            start_span = self.tracer.start_span(operation_name=name, child_of=span_ctx, tags=span_tags)
        except Exception:
            logger.exception("failed to start span, span_ctx: {}, headers: {}, tracer: {}".format(span_ctx, headers, self.tracer))
        if not start_span:
            return self.get_response(request)
        with start_span as span:
            try:
                self.inject_span(span=span, request=request)
                tracing.trace_id = codecs.span_context_to_string(
                    trace_id=span.trace_id, span_id=span.span_id,
                    parent_id=span.parent_id, flags=span.flags)
            except Exception:
                logger.exception("failed to inject span, span_ctx: {}, headers: {}, tracer: {}".format(span_ctx, headers, self.tracer))

            response = self.get_response(request)
            try:
                response['yt_trace_id'] = span.trace_id
            except Exception:
                logger.exception("failed to append yt_trace_id, span_ctx: {}, headers: {}, tracer: {}".format(span_ctx, headers, self.tracer))

            #response[TRACE_ID_HEADER] = request.META.get(TRACE_ID_HEADER, "")

        if response is None:
            response = self.get_response(request)

        return response

    def trip_headers(self, request: HttpRequest):
        ## 将headers头部django默认添加的http_，做一个trip
        headers = {}
        for key, value in request.META.items():
            key = key.lower().replace('_', '-')
            if key.startswith('http-'):
                key = key[5:]
            headers[key] = value
        return headers


    def inject_span(self, span: Span, request: HttpRequest):
        self.tracer.inject(span, opentracing.Format.HTTP_HEADERS, request.META)

    def gen_span_name(self, request: HttpRequest) -> str:
        full_path = request.get_full_path()
        try:
            resolver_match = resolve(full_path.split('?')[0])  # type: ResolverMatch
            path_to_use = self.clean_path(getattr(resolver_match, "route", "")) or resolver_match.view_name
            return '{} {}'.format(request.method, path_to_use.lstrip('/'))
        except Exception as e:
            _ = e
            logger.exception("failed to gen_span_name for: {}".format(full_path))
        # fallback to previous way
        return '{} {}'.format(request.method, request.get_full_path().lstrip('/').split('?')[0])

    OTHER_REGEX = re.compile("[\\^?$]")
    VARIABLE_REGEX = re.compile("\\(\\(?\\?P<(\\w+)>[^/]+\\)")

    def clean_path(self, path):
        _ = self
        if path:
            try:
                path = self.VARIABLE_REGEX.sub("__\\g<1>__", path)
                path = self.OTHER_REGEX.sub("", path)
            except:
                pass
        return path

def _tracing_injection(fn):
    def _call(*args, **kwargs):
        request = args[1]

        try:
            if tracing.trace_id:
                request.headers[TRACE_ID_HEADER] = tracing.trace_id
        except Exception:
            pass

        return fn(*args, **kwargs) # actual call

    return _call


# inject session prepare request
sys = __import__("sys")
session = sys.modules['requests.sessions']
session.Session.prepare_request = _tracing_injection(session.Session.prepare_request)


from django.conf import settings
from custom_jaeger.utils import tracing_enabled
TRACING_CONFIG = getattr(settings, "TRACING_CONFIG", {})  # type: dict

"""
示例：

TRACING_CONFIG = {
    "sql": True,
    "celery": True,
    "redis": True
}
"""

if TRACING_CONFIG.get("sql"):
    def sql_as_name(func, *args, **kwargs):
        # sql = str(args[1])
        # if len(sql) < 60:
        #     return sql
        # try:
        #     if sql.startswith("UPDATE"):
        #         return sql[0:sql.index("` ") + 1]
        #     if sql.startswith("INSERT"):
        #         return sql[0:sql.index("` ") + 1]
        #     if sql.startswith("DELETE"):
        #         return sql[0:sql.index("` ") + 1]
        #     if sql.startswith("SELECT"):
        #         return sql[0:sql.index("`.") + 1]
        # except:
        #     return sql[:60]
        return "DB_QUERY"


    def span_processor(func, span, *args, **kwargs):
        span.set_tag(tags.DATABASE_STATEMENT, args[1])
        span.set_tag(tags.DATABASE_INSTANCE, TRACER_SERVICE_NAME)
        span.set_tag(tags.SPAN_KIND, tags.SPAN_KIND_RPC_CLIENT)


    # patch MySQLdb
    # from MySQLdb.cursors import Cursor
    # Cursor.execute = tracing_enabled(Cursor.execute, sql_as_name, span_processor)

    # 关键说明：
    # - CursorWrapper: 生产环境 (DEBUG=False) 使用
    # - CursorDebugWrapper: 开发环境 (DEBUG=True) 使用，继承自 CursorWrapper
    # - 所以先 patch 父类 CursorWrapper，再 patch 子类 CursorDebugWrapper

    try:
        from django.db.backends.utils import CursorWrapper, CursorDebugWrapper

        # 1. 先 patch 父类（生产环境）
        CursorWrapper.execute = tracing_enabled(
            CursorWrapper.execute, sql_as_name, span_processor
        )

        # 2. 再 patch 子类（开发环境）
        CursorDebugWrapper.execute = tracing_enabled(
            CursorDebugWrapper.execute, sql_as_name, span_processor
        )
    except ImportError as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Failed to patch Django Cursor classes: {e}")

    # 如果上面的都失败，再尝试 patch PyMySQL
    try:
        from pymysql import cursors

        for cursor_class_name in dir(cursors):
            cursor_class = getattr(cursors, cursor_class_name)
            if (isinstance(cursor_class, type)
                    and issubclass(cursor_class, cursors.Cursor)
                    and cursor_class is not cursors.Cursor):
                if hasattr(cursor_class, 'execute'):
                    cursor_class.execute = tracing_enabled(
                        cursor_class.execute, sql_as_name, span_processor
                    )
    except ImportError as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Failed to patch PyMySQL cursors: {e}")


if TRACING_CONFIG.get("celery"):
    def celery_name(func, *args, **kwargs):
        return "CELERY"

    def celery_span_processor(func, span, *args, **kwargs):
        # task name
        span.set_tag(tags.COMPONENT, getattr(args[0], "name", ""))
    from celery.app.task import Task
    Task.apply_async = tracing_enabled(Task.apply_async, name_generator=celery_name, span_processor=celery_span_processor)


if TRACING_CONFIG.get("redis"):
    def redis_name(func, *args, **kwargs):
        return "REDIS"
        # try:
        #     return "REDIS:" + args[1]
        # except:
        #     return "REDIS:" + func.__name__

    def redis_processor(func, span, *args, **kwargs):
        if len(args) > 2:
            # 有命令和参数：GET key, SET key value
            statement = f"{args[1]} {args[2]}"
        elif len(args) == 2:
            # 只有命令：PING
            statement = str(args[1])
        else:
            statement = "UNKNOWN"

        # span.set_tag(logs.MESSAGE, args[1] + " " + args[2])
        # 关键：使用 tags 而不是 logs
        span.set_tag(tags.DATABASE_STATEMENT, statement)
        span.set_tag(tags.DATABASE_INSTANCE, TRACER_SERVICE_NAME)
        span.set_tag(tags.COMPONENT, "redis")
    from redis.client import Redis
    Redis.execute_command = tracing_enabled(Redis.execute_command, name_generator=redis_name, span_processor=redis_processor)


if TRACING_CONFIG.get("httpx"):
    def httpx_name(func, *args, **kwargs):
        """生成 httpx 请求的 span 名称"""
        try:
            # httpx.Client.send(self, request, *, stream=False, ...)
            if len(args) >= 2:
                request = args[1]
                # request 是 httpx.Request 对象
                if hasattr(request, 'method') and hasattr(request, 'url'):
                    return f"HTTPX {request.method} {request.url}"
        except:
            pass
        return "HTTPX_REQUEST"

    def httpx_span_processor(func, span, *args, **kwargs):
        """设置 httpx span 的标签"""
        try:
            # httpx.Client.send(self, request, *, stream=False, ...)
            # args[1] 是 httpx.Request 对象
            if len(args) >= 2:
                request = args[1]
                if hasattr(request, 'method') and hasattr(request, 'url'):
                    span.set_tag(tags.HTTP_METHOD, request.method)
                    span.set_tag(tags.HTTP_URL, str(request.url))
                    span.set_tag(tags.SPAN_KIND, tags.SPAN_KIND_RPC_CLIENT)

                    # 可选：记录请求头
                    if hasattr(request, 'headers') and request.headers:
                        span.set_tag("http.headers", dict(request.headers))
        except Exception as e:
            logger.warning(f"Failed to set httpx span tags: {e}")

    # Patch httpx
    try:
        import httpx

        httpx.Client.send = tracing_enabled(
            httpx.Client.send,
            name_generator=httpx_name,
            span_processor=httpx_span_processor
        )
    except ImportError:
        logger.warning("httpx not found, skipping httpx tracing")
    except Exception as e:
        logger.warning(f"Failed to patch httpx: {e}")


if TRACING_CONFIG.get("elasticsearch"):
    def elasticsearch_search_name(func, *args, **kwargs):
        """生成 ES search 的 span 名称"""
        try:
            if len(args) >= 2:
                index = args[1]
                return f"ES_SEARCH {index}"
            elif 'index' in kwargs:
                return f"ES_SEARCH {kwargs['index']}"
        except:
            pass
        return "ES_SEARCH"

    def elasticsearch_search_processor(func, span, *args, **kwargs):
        """设置 ES search span 的标签"""
        try:
            # 获取索引名
            if len(args) >= 2:
                index = args[1]
            else:
                index = kwargs.get('index', 'unknown')

            # 获取查询体
            body = kwargs.get('body') or (args[2] if len(args) >= 3 else None)

            span.set_tag("db.type", "elasticsearch")
            span.set_tag("db.instance", index)
            span.set_tag("db.operation", "search")
            span.set_tag(tags.SPAN_KIND, tags.SPAN_KIND_RPC_CLIENT)

            # 记录查询类型
            if body:
                if 'knn' in body:
                    span.set_tag("es.query_type", "knn_hybrid")
                if 'query' in body:
                    span.set_tag("es.query", json.dumps(body.get('query', {}), ensure_ascii=False))
                if 'size' in body:
                    span.set_tag("es.size", body['size'])

        except Exception as e:
            logger.warning(f"Failed to set elasticsearch span tags: {e}")

    try:
        from elasticsearch import Elasticsearch

        # 只 patch search 方法
        Elasticsearch.search = tracing_enabled(
            Elasticsearch.search,
            name_generator=elasticsearch_search_name,
            span_processor=elasticsearch_search_processor
        )

    except ImportError:
        logger.warning("elasticsearch not found, skipping elasticsearch tracing")
    except Exception as e:
        logger.warning(f"Failed to patch elasticsearch: {e}")