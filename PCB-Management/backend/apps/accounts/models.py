from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    class Role(models.TextChoices):
        ADMIN = "admin", "管理员"
        TESTER = "tester", "测试员"

    phone = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="联系电话"
    )

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.TESTER,
        verbose_name="用户权限"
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
        verbose_name = "用户"
        verbose_name_plural = "用户"

    def __str__(self):
        return self.username
