from __future__ import annotations


class WebTokenRenewMiddleware:
    """将续期后的 web token 下发到响应头。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        renew_state = getattr(request, 'web_token_renew_state', '')
        if request.path.startswith('/web_api/zhizhou_pro/'):
            if not renew_state:
                renew_state = 'not_triggered'
            # 临时调试头：标识本次请求的续期判定结果
            response['X-Web-Token-Renew-State'] = renew_state

        new_token = getattr(request, 'new_web_token', None)
        if new_token and request.path.startswith('/web_api/zhizhou_pro/'):
            # 同时兼容历史前端读取 web-token 的逻辑。
            response['X-Web-Token'] = new_token
            response['web-token'] = new_token

        return response
