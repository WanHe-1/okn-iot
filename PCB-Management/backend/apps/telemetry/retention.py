import threading
import time
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import SensorReading

_PRUNE_INTERVAL_SECONDS = 60 * 60
_prune_lock = threading.Lock()
_last_prune_monotonic = 0.0


def prune_old_readings(days=None):
    """删除超过保留天数的采样记录，返回删除条数。"""

    if days is None:
        days = getattr(settings, "PCB_READING_RETENTION_DAYS", 7)

    days = max(int(days), 1)
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _details = SensorReading.objects.filter(
        received_at__lt=cutoff
    ).delete()
    return deleted


def maybe_prune_old_readings():
    """最多每小时清理一次，避免每次上报都执行删除查询。"""

    global _last_prune_monotonic

    now = time.monotonic()
    if now - _last_prune_monotonic < _PRUNE_INTERVAL_SECONDS:
        return 0

    with _prune_lock:
        now = time.monotonic()
        if now - _last_prune_monotonic < _PRUNE_INTERVAL_SECONDS:
            return 0

        _last_prune_monotonic = now
        try:
            return prune_old_readings()
        except Exception:
            # 清理失败不应影响正常的数据上报。
            return 0
