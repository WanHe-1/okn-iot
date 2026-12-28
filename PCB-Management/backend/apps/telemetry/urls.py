from django.urls import path

from .views import (
    DeviceDetailView,
    DeviceListView,
    TelemetryIngestView,
    dashboard_page,
    device_page,
)

app_name = "telemetry"

urlpatterns = [
    # 页面
    path("", dashboard_page, name="dashboard"),
    path("devices/<str:device_id>/", device_page, name="device-detail"),
    # 前端只读接口
    path("api/v1/devices/", DeviceListView.as_view(), name="api-device-list"),
    path(
        "api/v1/devices/<str:device_id>/",
        DeviceDetailView.as_view(),
        name="api-device-detail",
    ),
    # Linux 采集端上报接口
    path(
        "api/v1/telemetry/ingest/",
        TelemetryIngestView.as_view(),
        name="api-ingest",
    ),
]
