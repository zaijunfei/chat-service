try:
    from opentracing import logs
    from opentracing.ext import tags

    sys = __import__("sys")
    session = sys.modules['requests.sessions']


    def processor(func, span, *args, **kwargs):
        # 从位置参数或关键字参数中提取
        method = kwargs.get("method") or (args[1] if len(args) > 1 else "UNKNOWN")
        url = kwargs.get("url") or (args[2] if len(args) > 2 else "UNKNOWN")

        # 使用标准 tags 而不是 logs
        span.set_tag(tags.HTTP_METHOD, method)
        span.set_tag(tags.HTTP_URL, url)
        span.set_tag(logs.MESSAGE, f"{method} {url}")
        # span.set_tag(logs.MESSAGE, kwargs.get("method") + " " + kwargs.get("url"))


    def gen_name(func, *args, **kwargs):
        return "REQUEST"


    try:
        from custom_jaeger.utils import tracing_enabled
        session.Session.request = tracing_enabled(session.Session.request, name_generator=gen_name, span_processor=processor)
    except ImportError:
        # django_jaeger_middleware 未安装时跳过追踪配置
        pass
except ImportError:
    # opentracing 未安装时跳过整个追踪模块
    pass
