from django.contrib import admin
from .models import Customer


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):

    list_display = (
        "code",
        "name",
        "contact_person",
        "phone",
        "email",
        "is_active",
        "created_at",
    )

    search_fields = (
        "code",
        "name",
        "contact_person",
        "phone",
        "email",
    )

    list_filter = (
        "is_active",
        "created_at",
    )

    ordering = ("-created_at",)
