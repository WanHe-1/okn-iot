import json

from django.contrib import admin
from django.utils.html import format_html

from .models import Device, SensorReading


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = (
        "device_id",
        "name",
        "location",
        "online_badge",
        "is_active",
        "last_seen",
        "last_ip",
    )
    list_filter = ("is_active",)
    search_fields = ("device_id", "name", "location", "last_ip")
    readonly_fields = ("last_seen", "last_ip", "created_at", "updated_at")
    ordering = ("device_id",)

    @admin.display(description="在线状态")
    def online_badge(self, obj):
        colors = {
            "online": "#16a34a",
            "offline": "#dc2626",
            "disabled": "#6b7280",
        }
        color = colors.get(obj.status, "#6b7280")
        return format_html(
            '<span style="color:{};font-weight:600;">● {}</span>',
            color,
            obj.status_label,
        )


@admin.register(SensorReading)
class SensorReadingAdmin(admin.ModelAdmin):
    list_display = ("device", "recorded_at", "received_at", "metrics_preview")
    list_filter = ("device",)
    search_fields = ("device__device_id",)
    readonly_fields = ("device", "recorded_at", "received_at", "metrics")
    date_hierarchy = "recorded_at"
    ordering = ("-recorded_at", "-id")

    @admin.display(description="传感器数据")
    def metrics_preview(self, obj):
        text = json.dumps(obj.metrics, ensure_ascii=False)
        return text if len(text) <= 80 else f"{text[:77]}..."
