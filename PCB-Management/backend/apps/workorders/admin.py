from django.contrib import admin
from .models import WorkOrder


@admin.register(WorkOrder)
class WorkOrderAdmin(admin.ModelAdmin):

    list_display = (
        "code",
        "name",
        "customer",
        "creator",
        "created_at",
    )

    search_fields = (
        "code",
        "name",
        "customer__name",
        "creator__username",
    )

    list_filter = (
        "customer",
        "created_at",
    )

    ordering = ("-created_at",)
