from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class Device(models.Model):
    """一台运行 Linux 采集程序的电脑（采集节点）。"""

    device_id = models.CharField(
        max_length=64,
        unique=True,
        verbose_name="设备编号",
    )
    name = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="设备名称",
    )
    location = models.CharField(
        max_length=120,
        blank=True,
        verbose_name="安装位置",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="是否启用",
    )
    last_seen = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="最后心跳时间",
    )
    last_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name="最后来源 IP",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间",
    )

    class Meta:
        verbose_name = "采集设备"
        verbose_name_plural = "采集设备"
        ordering = ["device_id"]

    def __str__(self):
        return self.device_id

    @property
    def is_online(self):
        if not self.is_active or self.last_seen is None:
            return False

        timeout = timedelta(
            seconds=getattr(settings, "PCB_DEVICE_OFFLINE_SECONDS", 15)
        )
        return timezone.now() - self.last_seen <= timeout

    @property
    def status(self):
        if not self.is_active:
            return "disabled"
        return "online" if self.is_online else "offline"

    @property
    def status_label(self):
        return {
            "online": "在线",
            "offline": "离线",
            "disabled": "已停用",
        }[self.status]


class SensorReading(models.Model):
    """一条传感器采样数据。"""

    device = models.ForeignKey(
        Device,
        on_delete=models.CASCADE,
        related_name="readings",
        verbose_name="采集设备",
    )
    recorded_at = models.DateTimeField(
        verbose_name="采集时间",
    )
    received_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="接收时间",
    )
    metrics = models.JSONField(
        default=dict,
        verbose_name="传感器数据",
    )

    class Meta:
        verbose_name = "传感器数据"
        verbose_name_plural = "传感器数据"
        ordering = ["-recorded_at", "-id"]
        indexes = [
            models.Index(
                fields=["device", "-recorded_at"],
                name="telemetry_r_device_rec_idx",
            ),
            models.Index(
                fields=["received_at"],
                name="telemetry_r_received_idx",
            ),
        ]

    def __str__(self):
        return f"{self.device.device_id} @ {self.recorded_at:%Y-%m-%d %H:%M:%S}"


class DeletedDevice(models.Model):
    """记录已被删除的设备编号，用于阻止同名设备被自动重新注册。"""

    device_id = models.CharField(
        max_length=64,
        unique=True,
        verbose_name="设备编号",
    )
    deleted_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="删除时间",
    )

    class Meta:
        verbose_name = "已删除设备"
        verbose_name_plural = "已删除设备"
        ordering = ["deleted_at"]

    def __str__(self):
        return self.device_id
