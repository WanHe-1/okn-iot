import secrets
from pathlib import Path

from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone


ALLOWED_PLAN_EXTENSIONS = {
    ".pdf", ".xlsx", ".xls", ".docx", ".doc"
}

MAX_PLAN_FILE_SIZE = 20 * 1024 * 1024


def validate_plan_file(file):
    extension = Path(file.name).suffix.lower()

    if extension not in ALLOWED_PLAN_EXTENSIONS:
        raise ValidationError("仅支持 PDF、Excel 或 Word 格式的文件。")

    if file.size > MAX_PLAN_FILE_SIZE:
        raise ValidationError("文件大小不能超过 20 MB。")


class WorkOrder(models.Model):

    class Status(models.TextChoices):
        DRAFT = "draft", "待下发"
        DISPATCHED = "dispatched", "已下发"
        MEMORY_CONFIRMED = "memory_confirmed", "内存已确认"
        RUNNING = "running", "测试中"
        ABORTED = "aborted", "已中止"
        COMPLETED = "completed", "已完成"

    code = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        verbose_name="工单编号"
    )

    name = models.CharField(
        max_length=150,
        verbose_name="工单名称"
    )

    plan_file = models.FileField(
        upload_to="workorder_plans/",
        validators=[validate_plan_file],
        blank=True,
        null=True,
        verbose_name="测试计划文件"
    )

    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        related_name="workorders",
        verbose_name="所属客户"
    )

    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_workorders",
        verbose_name="创建人"
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建日期"
    )

    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.DRAFT,
        verbose_name="工单状态"
    )

    dispatched_device = models.ForeignKey(
        "pcbtest.TestDevice",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="work_orders",
        verbose_name="下发设备"
    )

    dispatched_at = models.DateTimeField(
        null=True, blank=True, verbose_name="下发时间"
    )

    started_at = models.DateTimeField(
        null=True, blank=True, verbose_name="开始测试时间"
    )

    finished_at = models.DateTimeField(
        null=True, blank=True, verbose_name="结束时间"
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间"
    )

    class Meta:
        verbose_name = "工单"
        verbose_name_plural = "工单"
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not (self.code or "").strip():
            prefix = f"WO-{timezone.localdate():%Y%m%d}"
            while True:
                candidate = f"{prefix}-{secrets.token_hex(2).upper()}"
                exists = WorkOrder.objects.filter(code=candidate)
                if self.pk:
                    exists = exists.exclude(pk=self.pk)
                if not exists.exists():
                    self.code = candidate
                    break
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"
