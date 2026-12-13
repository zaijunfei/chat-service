from django.core.cache import cache

class StopFlagManager:
    timeout = 600
    cache_key_prefix = "generate_task_stopped"

    @classmethod
    def _generate_stopped_cache_key(cls, task_id: str) -> str:
        return f"{cls.cache_key_prefix}:{task_id}"

    @classmethod
    def set_stop_flag(cls, task_id: str) -> None:
        stopped_cache_key = cls._generate_stopped_cache_key(task_id)
        cache.set(stopped_cache_key, 1, timeout=cls.timeout)

    @classmethod
    def check_is_stopped(cls, task_id: str) -> bool:
        stopped_cache_key = cls._generate_stopped_cache_key(task_id)
        result = cache.get(stopped_cache_key)
        return result is not None
