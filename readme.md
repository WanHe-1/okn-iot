@'
from django.db import models


class Customer(models.Model):

    name = models.CharField(
        max_length=150,
        verbose_name="客户名称"
    )

    code = models.CharField(
        max_length=50,
        unique=True,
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

    def __str__(self):
        return f"{self.code} - {self.name}"
'@ | Set-Content -Encoding UTF8 apps\customers\models.py