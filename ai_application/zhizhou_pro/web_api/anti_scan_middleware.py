"""
Web API 接口防扫描中间件

策略：
- 已登录用户：用 IP + user_id 联合标识，同一 IP 下不同用户互不影响
- 未登录请求（验证码、登录等）：用纯 IP 限流
- 突发检测 + 404 扫描检测始终基于纯 IP（这些是扫描器行为，不会是正常用户）

配置存储在数据库 ZZAntiScanConfig 表中，通过 Redis cache 加速读取（60秒刷新）。
"""
import logging

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

from app.core.utils.string_utils import get_request_ip

logger = logging.getLogger(__name__)

# 只拦截 web_api 用户端路径
WEB_API_PREFIX = '/web_api/zhizhou_pro/'

# 认证相关路径后缀（未登录，用纯 IP 限流）
AUTH_PATH_SUFFIXES = (
    '/auth/captcha/send',
    '/auth/captcha/login',
    '/auth/wechat/login',
    '/auth/wechat/open_appid',
    '/payment/wechat_pay_notify',
    '/payment/wechat_refund_notify',
)

# HLS 密钥下发：播放器匿名高频拉取，自带签名令牌鉴权，不走防扫描限流。
HLS_KEY_PATH_SUFFIXES = (
    '/colearnmaic/hls-key',
    '/colearn_video/hls-key',
)

# Redis key 前缀
KEY_PREFIX = 'anti_scan'

# 配置默认值
_DEFAULTS = {
    'ANTI_SCAN_ENABLED': True,
    'ANTI_SCAN_GLOBAL_RATE': 60,
    'ANTI_SCAN_GLOBAL_WINDOW': 10,
    'ANTI_SCAN_ANON_RATE': 200,
    'ANTI_SCAN_ANON_WINDOW': 10,
    'ANTI_SCAN_AUTH_RATE': 60,
    'ANTI_SCAN_AUTH_WINDOW': 60,
    'ANTI_SCAN_404_THRESHOLD': 30,
    'ANTI_SCAN_404_WINDOW': 60,
    'ANTI_SCAN_BURST_RATE': 100,
    'ANTI_SCAN_BAN_DURATION': 300,
}


def _load_config() -> dict:
    """一次性加载全部配置（cache 加速），每个请求只调一次"""
    try:
        from zhizhou_pro.models.anti_scan_alert import ZZAntiScanConfig
        return ZZAntiScanConfig.get_config()
    except Exception as e:
        logger.error(f'[AntiScan] Failed to load config: {e}')
        return _DEFAULTS.copy()


def _is_auth_path(path):
    """判断是否是未登录的认证接口"""
    return any(path.endswith(suffix) for suffix in AUTH_PATH_SUFFIXES)


def _get_user_id(request):
    """从 header 中的 token 轻量解析 user_id，不查库不做完整认证

    仅用于限流标识，解析失败返回 None（当作未登录处理）
    """
    token = request.META.get('HTTP_WEB_TOKEN', '')
    if not token:
        return None
    try:
        import jwt
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[getattr(settings, 'JWT_ALGORITHM', 'HS256')],
            options={'verify_exp': False},  # 不校验过期，只提取 user_id
        )
        user_id = payload.get('user_id')
        return str(user_id) if user_id else None
    except Exception:
        return None


def _incr_counter(key, timeout):
    """安全地递增计数器，key 不存在时初始化"""
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=timeout)


def _blocked_response(message='请求过于频繁，请稍后再试', status=429):
    return JsonResponse({'code': '50000', 'message': message}, status=status)


class WebApiAntiScanMiddleware:
    """Web API 防扫描中间件

    已登录用户：IP + user_id 联合限流，同 IP 不同用户互不影响
    未登录请求：纯 IP 限流
    突发检测 / 404 检测：始终基于纯 IP
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith(WEB_API_PREFIX):
            return self.get_response(request)

        # 每个请求只加载一次配置
        cfg = _load_config()

        if not cfg.get('ANTI_SCAN_ENABLED', True):
            return self.get_response(request)

        # 加密播放密钥回调必须匿名可达，否则小程序/HLS 会直接 403。
        if any(request.path.endswith(suffix) for suffix in HLS_KEY_PATH_SUFFIXES):
            return self.get_response(request)

        ip = get_request_ip(request)

        # ── 1. IP 封禁检查 ──
        ban_key = f'{KEY_PREFIX}:ban:{ip}'
        if cache.get(ban_key):
            logger.warning(f'[AntiScan] Blocked banned IP: {ip}, path: {request.path}')
            return _blocked_response(status=403)
        burst_rate = cfg.get('ANTI_SCAN_BURST_RATE', 100)
        burst_key = f'{KEY_PREFIX}:burst:{ip}'
        burst_count = cache.get(burst_key, 0)
        if burst_count >= burst_rate:
            self._ban_ip(ip, cfg, reason='burst', path=request.path,
                         trigger_count=burst_count, threshold=burst_rate, window=1)
            return _blocked_response(status=403)
        _incr_counter(burst_key, timeout=1)

        # ── 3. 认证接口限流（纯 IP，未登录场景）──
        if _is_auth_path(request.path):
            auth_rate = cfg.get('ANTI_SCAN_AUTH_RATE', 60)
            auth_window = cfg.get('ANTI_SCAN_AUTH_WINDOW', 60)
            auth_key = f'{KEY_PREFIX}:auth:{ip}'
            auth_count = cache.get(auth_key, 0)
            if auth_count >= auth_rate:
                self._ban_ip(ip, cfg, reason='auth_rate', path=request.path,
                             trigger_count=auth_count, threshold=auth_rate, window=auth_window)
                return _blocked_response(message='操作过于频繁，请稍后再试')
            _incr_counter(auth_key, timeout=auth_window)
            return self.get_response(request)

        # ── 4. 业务接口限流 ──
        user_id = _get_user_id(request)

        if user_id:
            # 用户级封禁检查
            user_ban_key = f'{KEY_PREFIX}:ban:user:{user_id}'
            if cache.get(user_ban_key):
                logger.warning(f'[AntiScan] Blocked banned user: {user_id}, ip={ip}')
                return _blocked_response()

            global_rate = cfg.get('ANTI_SCAN_GLOBAL_RATE', 60)
            global_window = cfg.get('ANTI_SCAN_GLOBAL_WINDOW', 10)
            global_key = f'{KEY_PREFIX}:user:{ip}:{user_id}'
            global_count = cache.get(global_key, 0)
            if global_count >= global_rate:
                self._ban_user(user_id, cfg, ip=ip, reason='user_rate', path=request.path,
                               trigger_count=global_count, threshold=global_rate, window=global_window)
                return _blocked_response()
            _incr_counter(global_key, timeout=global_window)
        else:
            anon_rate = cfg.get('ANTI_SCAN_ANON_RATE', 200)
            anon_window = cfg.get('ANTI_SCAN_ANON_WINDOW', 10)
            anon_key = f'{KEY_PREFIX}:anon:{ip}'
            anon_count = cache.get(anon_key, 0)
            if anon_count >= anon_rate:
                self._ban_ip(ip, cfg, reason='anon_rate', path=request.path,
                             trigger_count=anon_count, threshold=anon_rate, window=anon_window)
                return _blocked_response(status=403)
            _incr_counter(anon_key, timeout=anon_window)

        # ── 执行请求 ──
        response = self.get_response(request)

        # ── 5. 404 扫描检测（纯 IP）──
        if response.status_code == 404:
            threshold_404 = cfg.get('ANTI_SCAN_404_THRESHOLD', 30)
            window_404 = cfg.get('ANTI_SCAN_404_WINDOW', 60)
            key_404 = f'{KEY_PREFIX}:404:{ip}'
            count_404 = cache.get(key_404, 0)
            if count_404 >= threshold_404:
                self._ban_ip(ip, cfg, reason='404_scan', path=request.path,
                             trigger_count=count_404, threshold=threshold_404, window=window_404)
            else:
                _incr_counter(key_404, timeout=window_404)

        return response

    def _ban_ip(self, ip, cfg, reason='unknown', path='',
               trigger_count=0, threshold=0, window=0):
        """封禁 IP"""
        ban_duration = cfg.get('ANTI_SCAN_BAN_DURATION', 300)
        cache.set(f'{KEY_PREFIX}:ban:{ip}', reason, timeout=ban_duration)
        logger.warning(f'[AntiScan] IP banned: {ip}, reason: {reason}, '
                       f'count: {trigger_count}/{threshold} in {window}s')
        self._record_and_notify(
            ip=ip, user_id='', reason=reason, ban_duration=ban_duration,
            path=path, trigger_count=trigger_count, threshold=threshold, window=window,
            notify_key=f'{KEY_PREFIX}:notify:{ip}:{reason}',
        )

    def _ban_user(self, user_id, cfg, ip='', reason='unknown', path='',
                  trigger_count=0, threshold=0, window=0):
        """封禁用户（不封 IP，避免误伤同 IP 其他用户）"""
        ban_duration = cfg.get('ANTI_SCAN_BAN_DURATION', 300)
        cache.set(f'{KEY_PREFIX}:ban:user:{user_id}', reason, timeout=ban_duration)
        logger.warning(f'[AntiScan] User banned: user={user_id}, ip={ip}, reason: {reason}, '
                       f'count: {trigger_count}/{threshold} in {window}s')
        self._record_and_notify(
            ip=ip, user_id=user_id, reason=reason, ban_duration=ban_duration,
            path=path, trigger_count=trigger_count, threshold=threshold, window=window,
            notify_key=f'{KEY_PREFIX}:notify:user:{user_id}:{reason}',
        )

    def _record_and_notify(self, ip, user_id, reason, ban_duration,
                           path, trigger_count, threshold, window, notify_key):
        """存储告警记录 + 发送钉钉通知（公共方法）"""
        # 存储告警记录
        try:
            from zhizhou_pro.models import ZZAntiScanAlertLog
            ZZAntiScanAlertLog.objects.create(
                ip=ip,
                reason=reason,
                ban_duration=ban_duration,
                path=path[:512] if path else '',
                user_id=user_id or '',
                trigger_count=trigger_count,
                threshold=threshold,
                window=window,
            )
        except Exception as e:
            logger.error(f'[AntiScan] Failed to save alert log: {e}')

        # 钉钉通知（同一 key 10分钟内不重复发送）
        if cache.get(notify_key):
            return
        cache.set(notify_key, 1, timeout=600)
        try:
            from app.libs.ding_robot import send_dingtalk_message_by_env2
            from zhizhou_pro.models import ZZAntiScanAlertLog
            reason_label = ZZAntiScanAlertLog.get_reason_label(reason)
            msg = (
                f'⚠️ [CoLearn API 防扫描告警]\n'
                f'IP: {ip}\n'
                f'原因: {reason_label}\n'
                f'触发详情: {window}秒内请求{trigger_count}次（阈值{threshold}）\n'
                f'封禁时长: {ban_duration}秒\n'
                f'请求路径: {path}'
            )
            if user_id:
                msg += f'\n用户标识: {user_id}'
            send_dingtalk_message_by_env2(msg)
        except Exception as e:
            logger.error(f'[AntiScan] Failed to send dingtalk: {e}')
