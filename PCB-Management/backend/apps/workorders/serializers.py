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
            "status",
            "dispatched_device",
            "dispatched_at",
            "started_at",
            "finished_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "creator",
            "status",
            "dispatched_device",
            "dispatched_at",
            "started_at",
            "finished_at",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)
