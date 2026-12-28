from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class TestDevice(models.Model):
    """上报状态的 PCB 测试设备/机台。"""

    class ProcessStatus(models.TextChoices):
        IDLE = "idle", "空闲"
        DISPATCHED = "dispatched", "已下发工单"
        MEMORY_CONFIRMED = "memory_confirmed", "内存已确认"
        RUNNING = "running", "测试中"
        ABORTED = "aborted", "已中止"

    device_key = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="设备标识",
    )
    position = models.CharField(max_length=120, blank=True, verbose_name="位置")
    cabinet_no = models.CharField(
        max_length=50, blank=True, verbose_name="机柜号"
    )
    ip = models.CharField(max_length=64, blank=True, verbose_name="IP")
    platform = models.CharField(max_length=80, blank=True, verbose_name="平台")
    station_no = models.CharField(
        max_length=50, blank=True, verbose_name="站号"
    )
    run_status = models.CharField(
        max_length=20, blank=True, default="", verbose_name="运行状态"
    )
    dimm_temperature = models.JSONField(
        default=list, blank=True, verbose_name="内存温度"
    )
    chamber_temperature = models.JSONField(
        default=list, blank=True, verbose_name="环温温度"
    )
    dimm_present = models.JSONField(
        default=list, blank=True, verbose_name="内存在位状态"
    )
    current_item = models.CharField(
        max_length=250, blank=True, verbose_name="当前测试项"
    )
    cells = models.JSONField(default=list, blank=True, verbose_name="单元状态")
    last_seen = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="最后上报时间"
    )
    work_order = models.ForeignKey(
        "workorders.WorkOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="devices",
        verbose_name="当前工单",
    )
    process_status = models.CharField(
        max_length=24,
        choices=ProcessStatus.choices,
        default=ProcessStatus.IDLE,
        verbose_name="流程状态",
    )
    memory_confirmed = models.BooleanField(
        default=False, verbose_name="内存已确认"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "设备状态"
        verbose_name_plural = "设备状态"
        ordering = ["device_key"]

    def __str__(self):
        return self.device_key

    @property
    def is_online(self):
        if self.last_seen is None:
            return False
        timeout = timedelta(
            seconds=getattr(settings, "PCB_DEVICE_OFFLINE_SECONDS", 15)
        )
        return timezone.now() - self.last_seen <= timeout

    @property
    def status(self):
        return "online" if self.is_online else "offline"

    @property
    def status_label(self):
        return "在线" if self.is_online else "离线"


class TestResult(models.Model):
    """按内存条上传的测试结果。"""

    class ResultStatus(models.TextChoices):
        PASS = "pass", "通过"
        FAIL = "fail", "失败"
        ERROR = "error", "异常"
        SKIPPED = "skipped", "跳过"
        RUNNING = "running", "测试中"

    work_order = models.ForeignKey(
        "workorders.WorkOrder",
        on_delete=models.CASCADE,
        related_name="test_results",
        verbose_name="工单",
    )
    device = models.ForeignKey(
        TestDevice,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="test_results",
        verbose_name="测试设备",
    )
    cell_no = models.CharField(max_length=30, blank=True, verbose_name="单元号")
    dimm_no = models.CharField(
        max_length=50, blank=True, verbose_name="内存条编号"
    )
    serial_number = models.CharField(
        max_length=100, blank=True, verbose_name="内存条序列号"
    )
    status = models.CharField(
        max_length=20,
        choices=ResultStatus.choices,
        default=ResultStatus.RUNNING,
        verbose_name="测试结果",
    )
    test_item = models.CharField(
        max_length=200, blank=True, verbose_name="测试项"
    )
    metrics = models.JSONField(default=dict, blank=True, verbose_name="测试详情")
    message = models.TextField(blank=True, verbose_name="说明")
    recorded_at = models.DateTimeField(default=timezone.now, verbose_name="测试时间")
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name="上传时间")

    class Meta:
        verbose_name = "测试结果"
        verbose_name_plural = "测试结果"
        ordering = ["-recorded_at", "-id"]
        indexes = [
            models.Index(
                fields=["work_order", "-recorded_at"],
                name="pcbtest_res_wo_rec_idx",
            ),
            models.Index(
                fields=["device", "-recorded_at"],
                name="pcbtest_res_dev_rec_idx",
            ),
        ]

    def __str__(self):
        ident = self.dimm_no or self.serial_number or f"#{self.pk}"
        return f"{self.work_order_id} / {ident} / {self.get_status_display()}"


class ControlCommand(models.Model):
    """下发给测试设备的控制指令及回执。"""

    class Action(models.TextChoices):
        DISPATCH = "dispatch", "下发工单"
        CONFIRM_MEMORY = "confirm_memory", "上内存确认"
        START = "start", "开始"
        ABORT = "abort", "中止"

    class Status(models.TextChoices):
        PENDING = "pending", "待设备确认"
        ACKED = "acked", "设备已确认"
        FAILED = "failed", "设备执行失败"

    device = models.ForeignKey(
        TestDevice,
        on_delete=models.CASCADE,
        related_name="commands",
        verbose_name="测试设备",
    )
    work_order = models.ForeignKey(
        "workorders.WorkOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="commands",
        verbose_name="工单",
    )
    action = models.CharField(max_length=24, choices=Action.choices, verbose_name="动作")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name="指令状态",
    )
    payload = models.JSONField(default=dict, blank=True, verbose_name="附加数据")
    message = models.TextField(blank=True, verbose_name="回执说明")
    delivered_at = models.DateTimeField(
        null=True, blank=True, verbose_name="下发时间"
    )
    acked_at = models.DateTimeField(null=True, blank=True, verbose_name="确认时间")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = "控制指令"
        verbose_name_plural = "控制指令"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.device_id} / {self.get_action_display()} / {self.get_status_display()}"
