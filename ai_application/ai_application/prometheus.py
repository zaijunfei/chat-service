from prometheus_client import (
    CollectorRegistry,
    ProcessCollector,
    PlatformCollector,
    GCCollector, Gauge,
)

REGISTRY = CollectorRegistry(auto_describe=True)

ProcessCollector(registry=REGISTRY)
PlatformCollector(registry=REGISTRY)
GCCollector(registry=REGISTRY)

# Worker 信息指标
WORKER_INFO = Gauge(
    "django_worker_info",
    "Django Gunicorn worker info",
    ["pid", "hostname"],
    registry=REGISTRY,
)
