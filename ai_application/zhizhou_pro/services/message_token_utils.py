"""消息 token 累加工具：刷题问答对齐旧知舟 2.0 的 Message.total_tokens 口径。

与能量明细统一：total_tokens 固定为 prompt_tokens + completion_tokens，
不采用网关返回的 total_tokens，避免统计与扣费口径不一致。
"""


def normalize_token_counts(
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
) -> tuple[int, int, int]:
    """统一 token 口径；total_tokens 参数保留兼容，但不参与计算。"""
    prompt_tokens = max(0, int(prompt_tokens or 0))
    completion_tokens = max(0, int(completion_tokens or 0))
    return prompt_tokens, completion_tokens, prompt_tokens + completion_tokens


def accumulate_message_tokens(
        message,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        save: bool = True,
) -> None:
    prompt_tokens, completion_tokens, total_tokens = normalize_token_counts(
        prompt_tokens, completion_tokens, total_tokens,
    )
    if not prompt_tokens and not completion_tokens:
        return

    message.message_tokens = (message.message_tokens or 0) + prompt_tokens
    message.answer_tokens = (message.answer_tokens or 0) + completion_tokens
    message.total_tokens = (message.total_tokens or 0) + total_tokens
    if save and getattr(message, 'id', None):
        message.save(update_fields=['message_tokens', 'answer_tokens', 'total_tokens'])
