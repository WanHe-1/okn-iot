from pathlib import Path

from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError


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

    code = models.CharField(
        max_length=50,
        unique=True,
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

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间"
    )

    class Meta:
        verbose_name = "工单"
        verbose_name_plural = "工单"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.code} - {self.name}"
