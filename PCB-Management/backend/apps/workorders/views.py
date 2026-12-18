from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from .models import WorkOrder
from .serializers import WorkOrderSerializer


class WorkOrderViewSet(viewsets.ModelViewSet):
    """
    工单管理接口：
    查询、创建、修改和删除工单。
    """

    queryset = WorkOrder.objects.select_related(
        "customer",
        "creator"
    ).all()

    serializer_class = WorkOrderSerializer
    permission_classes = [IsAuthenticated]
