from rest_framework import serializers
from .models import WorkOrder


class WorkOrderSerializer(serializers.ModelSerializer):

    class Meta:
        model = WorkOrder
        fields = [
            "id",
            "code",
            "name",
            "plan_file",
            "customer",
            "creator",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "creator",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)
