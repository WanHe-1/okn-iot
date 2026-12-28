import secrets

from django.db import models
from django.utils import timezone


class Customer(models.Model):

    name = models.CharField(
        max_length=150,
        verbose_name="客户名称"
    )

    code = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        verbose_name="客户编号"
    )

    contact_person = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="联系人"
    )

    phone = models.CharField(
        max_length=30,
        blank=True,
        verbose_name="联系电话"
    )

    email = models.EmailField(
        blank=True,
        verbose_name="联系邮箱"
    )

    address = models.TextField(
        blank=True,
        verbose_name="客户地址"
    )

    description = models.TextField(
        blank=True,
        verbose_name="备注"
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name="是否启用"
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间"
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间"
    )

    class Meta:
        verbose_name = "客户"
        verbose_name_plural = "客户"
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not (self.code or "").strip():
            prefix = f"CUST-{timezone.localdate():%Y%m%d}"
            while True:
                candidate = f"{prefix}-{secrets.token_hex(2).upper()}"
                exists = Customer.objects.filter(code=candidate)
                if self.pk:
                    exists = exists.exclude(pk=self.pk)
                if not exists.exists():
                    self.code = candidate
                    break
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"
