"""模型提供方别名：Qwen 与通义使用同一厂商。"""


def canonical_model_provider(provider: str) -> str:
    return 'tongyi' if provider in ('qwen', 'tongyi') else provider


def matching_model_providers(provider: str) -> tuple[str, ...]:
    return ('qwen', 'tongyi') if provider in ('qwen', 'tongyi') else (provider,)
