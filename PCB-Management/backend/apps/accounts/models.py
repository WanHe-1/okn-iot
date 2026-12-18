from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    class Role(models.TextChoices):
        SUPERADMIN = "superadmin", "超级管理员"
        ADMIN = "admin", "管理员"
        ENGINEER = "engineer", "工程师"
        VIEWER = "viewer", "只读用户"

    phone = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="联系电话"
    )

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.VIEWER,
        verbose_name="用户角色"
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