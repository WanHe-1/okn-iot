import hmac
import ipaddress
import json
import logging
import math
import re

from django.conf import settings
from django.db import transaction
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .metrics import build_catalog
from .models import DeletedDevice, Device, SensorReading
from .retention import maybe_prune_old_readings

logger = logging.getLogger(__name__)

DEVICE_ID_RE = re.compile(r"^(?=.*[A-Za-z0-9])[A-Za-z0-9_.-]{1,64}$")
MAX_METRIC_COUNT = 64
MAX_METRIC_KEY_LENGTH = 64
MAX_METRIC_TEXT_LENGTH = 200
MAX_METRICS_BYTES = 16 * 1024
MAX_READING_LIMIT = 500


def _iso(value):
    return value.isoformat() if value is not None else None


def serialize_device(device):
    online = device.is_online
    return {
        "id": device.id,
        "device_id": device.device_id,
        "name": device.name,
        "location": device.location,
        "is_active": device.is_active,
        "online": online,
        "status": device.status,
        "status_label": device.status_label,
        "last_seen": _iso(device.last_seen),
        "last_ip": device.last_ip,
        "created_at": _iso(device.created_at),
        "updated_at": _iso(device.updated_at),
    }


def serialize_reading(reading):
    return {
        "id": reading.id,
        "recorded_at": _iso(reading.recorded_at),
        "received_at": _iso(reading.received_at),
        "metrics": reading.metrics if isinstance(reading.metrics, dict) else {},
    }


def _clean_metrics(raw_metrics):
    """校验并规范化上报的传感器指标。空对象或 None 表示只发心跳。"""

    if raw_metrics is None:
        return None
    if not isinstance(raw_metrics, dict):
        raise ValueError("metrics 必须是 JSON 对象，例如 {\"temperature\": 36.5}。")
    if not raw_metrics:
        return None
    if len(raw_metrics) > MAX_METRIC_COUNT:
        raise ValueError(f"单次上报的指标数量不能超过 {MAX_METRIC_COUNT} 个。")

    cleaned = {}
    for raw_key, value in raw_metrics.items():
        if not isinstance(raw_key, str):
            raise ValueError("指标名称必须是字符串。")
        key = raw_key.strip()
        if not key or len(key) > MAX_METRIC_KEY_LENGTH:
            raise ValueError(
                f"指标名称长度必须在 1-{MAX_METRIC_KEY_LENGTH} 个字符之间。"
            )
        if key in cleaned:
            raise ValueError(f"指标名称重复：{key}")

        if value is None or isinstance(value, bool) or isinstance(value, str):
            if isinstance(value, str) and len(value) > MAX_METRIC_TEXT_LENGTH:
                raise ValueError(
                    f"指标 {key} 的文本值不能超过 {MAX_METRIC_TEXT_LENGTH} 个字符。"
                )
        elif isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"指标 {key} 的数值无效。")
        else:
            raise ValueError(f"指标 {key} 的值必须是数字、布尔值、文本或 null。")

        cleaned[key] = value

    try:
        encoded = json.dumps(
            cleaned,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("metrics 不是有效的 JSON 数据。") from exc

    if len(encoded) > MAX_METRICS_BYTES:
        raise ValueError("单次上报的 metrics 数据不能超过 16 KB。")

    return cleaned


def _parse_recorded_at(raw_value):
    if raw_value is None or raw_value == "":
        return timezone.now()
    if not isinstance(raw_value, str):
        raise ValueError("timestamp 必须是 ISO 8601 格式的字符串。")

    parsed = parse_datetime(raw_value.strip())
    if parsed is None:
        raise ValueError(
            "timestamp 格式无效，请使用 ISO 8601，例如 2026-12-28T10:30:00+08:00。"
        )
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_default_timezone())
    return parsed


def _clean_optional_text(payload, field, max_length):
    value = payload.get(field)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是字符串。")
    value = value.strip()
    if len(value) > max_length:
        raise ValueError(f"{field} 不能超过 {max_length} 个字符。")
    return value


def _extract_source_ip(request):
    remote = request.META.get("REMOTE_ADDR", "")
    try:
        return str(ipaddress.ip_address(remote))
    except ValueError:
        return None


def _extract_ingest_token(request):
    token = (request.headers.get("X-Ingest-Token") or "").strip()
    if token:
        return token

    authorization = request.headers.get("Authorization", "")
    if authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    return ""


def _catalog_extra_keys(readings):
    extra_keys = []
    seen = set()
    for reading in readings:
        metrics = reading.metrics if isinstance(reading.metrics, dict) else {}
        for key in metrics:
            if isinstance(key, str) and key and key not in seen:
                seen.add(key)
                extra_keys.append(key)
    return extra_keys


class DeviceListView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        devices = list(Device.objects.all())
        online_count = sum(1 for device in devices if device.is_online)

        return Response(
            {
                "devices": [serialize_device(device) for device in devices],
                "total": len(devices),
                "online": online_count,
                "offline": len(devices) - online_count,
                "server_time": _iso(timezone.now()),
                "offline_after_seconds": getattr(
                    settings, "PCB_DEVICE_OFFLINE_SECONDS", 15
                ),
            }
        )


class DeviceDetailView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, device_id):
        device = Device.objects.filter(device_id=device_id).first()
        if device is None:
            return Response(
                {"detail": "设备不存在。"},
                status=status.HTTP_404_NOT_FOUND,
            )

        limit = getattr(settings, "PCB_READING_PAGE_SIZE", 60)
        raw_limit = request.query_params.get("limit")
        if raw_limit is not None:
            try:
                limit = int(raw_limit)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "limit 必须是整数。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            limit = max(1, min(limit, MAX_READING_LIMIT))
        else:
            limit = max(1, min(int(limit), MAX_READING_LIMIT))

        readings = list(
            device.readings.order_by("-recorded_at", "-id")[:limit]
        )
        latest = readings[0] if readings else None
        now = timezone.now()

        return Response(
            {
                "device": serialize_device(device),
                "latest": serialize_reading(latest) if latest else None,
                "readings": [serialize_reading(item) for item in readings],
                "catalog": build_catalog(_catalog_extra_keys(readings)),
                "server_time": _iso(now),
                "offline_after_seconds": getattr(
                    settings, "PCB_DEVICE_OFFLINE_SECONDS", 15
                ),
                "limit": limit,
            }
        )

    def delete(self, request, device_id):
        device = Device.objects.filter(device_id=device_id).first()
        if device is None:
            return Response(
                {"detail": "设备不存在。"},
                status=status.HTTP_404_NOT_FOUND,
            )

        device.delete()
        DeletedDevice.objects.get_or_create(device_id=device_id)
        logger.info("删除采集设备 %s（含历史数据），并加入黑名单", device_id)
        return Response({"ok": True, "deleted": device_id})


class TelemetryIngestView(APIView):
    """Linux 采集端上报心跳和传感器数据的统一入口。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        expected_token = (getattr(settings, "PCB_INGEST_TOKEN", "") or "").strip()
        if not expected_token:
            return Response(
                {"detail": "服务端未配置采集令牌，已拒绝上报。"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        provided_token = _extract_ingest_token(request)
        if not provided_token or not hmac.compare_digest(
            provided_token, expected_token
        ):
            return Response(
                {"detail": "无效的采集令牌。"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        payload = request.data
        if not isinstance(payload, dict):
            return Response(
                {"detail": "请求体必须是 JSON 对象。"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_device_id = payload.get("device_id")
        if not isinstance(raw_device_id, str):
            return Response(
                {"detail": "缺少 device_id，或 device_id 不是字符串。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        device_id = raw_device_id.strip()
        if not DEVICE_ID_RE.fullmatch(device_id):
            return Response(
                {
                    "detail": (
                        "device_id 只能包含字母、数字、下划线、短横线和点，"
                        "长度 1-64，且至少包含一个字母或数字。"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if DeletedDevice.objects.filter(device_id=device_id).exists():
            return Response(
                {"detail": f"设备 {device_id} 已被删除，禁止重新注册。"},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            device_name = _clean_optional_text(payload, "device_name", 100)
            location = _clean_optional_text(payload, "location", 120)
            metrics = _clean_metrics(payload.get("metrics"))
            recorded_at = _parse_recorded_at(payload.get("timestamp"))
        except ValueError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        source_ip = _extract_source_ip(request)
        created = False

        with transaction.atomic():
            device, created = Device.objects.get_or_create(device_id=device_id)

            device.last_seen = now
            if source_ip:
                device.last_ip = source_ip
            if device_name and not device.name:
                device.name = device_name
            if location and not device.location:
                device.location = location
            device.save()

            reading = None
            if metrics:
                reading = SensorReading.objects.create(
                    device=device,
                    recorded_at=recorded_at,
                    metrics=metrics,
                )

        if created:
            logger.info(
                "自动注册采集设备 %s（来源 %s）",
                device.device_id,
                source_ip or "unknown",
            )

        if reading is not None:
            maybe_prune_old_readings()

        response_data = {
            "ok": True,
            "device_id": device.device_id,
            "online": device.is_online,
            "status": device.status,
            "reading_id": reading.id if reading else None,
            "recorded_at": _iso(reading.recorded_at) if reading else None,
            "server_time": _iso(now),
        }
        return Response(
            response_data,
            status=(
                status.HTTP_201_CREATED
                if reading is not None
                else status.HTTP_200_OK
            ),
        )


def dashboard_page(request):
    return render(request, "telemetry/dashboard.html")


def device_page(request, device_id):
    device = Device.objects.filter(device_id=device_id).only("name").first()
    return render(
        request,
        "telemetry/device_detail.html",
        {"device_id": device_id, "device_name": device.name if device else ""},
    )
