def get_request_ip(request):
    ip_address = request.META.get('HTTP_X_REAL_IP', '')
    if not ip_address:
        ip_address = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if not ip_address:
        ip_address = request.META.get('REMOTE_ADDR', '')
    return ip_address
