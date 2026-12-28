from django.contrib import admin
from django.utils.html import format_html

from .models import ControlCommand, TestDevice, TestResult


@admin.register(TestDevice)
class TestDeviceAdmin(admin.ModelAdmin):
    list_display = (
        "device_key",
        "position",
        "cabinet_no",
        "ip",
        "platform",
        "station_no",
        "run_status",
        "process_status",
        "online_badge",
        "last_seen",
    )
    list_filter = ("process_status", "run_status")
    search_fields = ("device_key", "position", "cabinet_no", "ip", "platform")
    readonly_fields = ("last_seen", "created_at", "updated_at")
    ordering = ("device_key",)

    @admin.display(description="在线状态")
    def online_badge(self, obj):
        color = "#16a34a" if obj.is_online else "#dc2626"
        return format_html(
            '<span style="color:{};font-weight:600;">● {}</span>',
            color,
            obj.status_label,
        )


@admin.register(TestResult)
class TestResultAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "work_order",
        "device",
        "cell_no",
        "dimm_no",
        "serial_number",
        "status",
        "test_item",
        "recorded_at",
    )
    list_filter = ("status", "work_order", "test_item")
    search_fields = ("dimm_no", "serial_number", "work_order__code", "test_item")
    readonly_fields = ("uploaded_at",)
    ordering = ("-recorded_at", "-id")


@admin.register(ControlCommand)
class ControlCommandAdmin(admin.ModelAdmin):
    list_display = ("id", "device", "work_order", "action", "status", "created_at")
    list_filter = ("action", "status")
    search_fields = ("device__device_key", "work_order__code")
    readonly_fields = ("created_at", "delivered_at", "acked_at")
    ordering = ("-created_at", "-id")
