import datetime

from django.utils import timezone


def utc2local(utc_time: datetime.datetime):
    return utc_time.astimezone(timezone.get_current_timezone())


def utc2str(utc_time: datetime.datetime, f: str = '%Y-%m-%d %H:%M:%S'):
    return utc2local(utc_time).strftime(f)


def now_str(f: str = '%Y-%m-%d %H:%M:%S'):
    return utc2str(timezone.now(), f)
