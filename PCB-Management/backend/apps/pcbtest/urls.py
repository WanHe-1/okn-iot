from django.urls import path

from .views import (
    ControlActionView,
    CustomerListCreateView,
    DeviceControlAckView,
    DeviceControlPollView,
    DeviceStatusIngestView,
    OverviewView,
    ResultIngestView,
    ResultListView,
    UserDetailView,
    UserListCreateView,
    WorkOrderListCreateView,
    WorkOrderPlanView,
    testing_page,
)

app_name = "pcbtest"

urlpatterns = [
    path("testing/", testing_page, name="testing-page"),
    path("api/v1/testing/overview/", OverviewView.as_view(), name="overview"),
    path(
        "api/v1/testing/device-status/",
        DeviceStatusIngestView.as_view(),
        name="device-status-ingest",
    ),
    path(
        "api/v1/testing/devices/<str:device_key>/control/",
        DeviceControlPollView.as_view(),
        name="device-control-poll",
    ),
    path(
        "api/v1/testing/devices/<str:device_key>/control/ack/",
        DeviceControlAckView.as_view(),
        name="device-control-ack",
    ),
    path(
        "api/v1/testing/results/",
        ResultListView.as_view(),
        name="result-list-create",
    ),
    path(
        "api/v1/testing/results/ingest/",
        ResultIngestView.as_view(),
        name="result-ingest",
    ),
    path(
        "api/v1/testing/control/",
        ControlActionView.as_view(),
        name="control",
    ),
    path(
        "api/v1/testing/customers/",
        CustomerListCreateView.as_view(),
        name="customer-list-create",
    ),
    path(
        "api/v1/testing/users/",
        UserListCreateView.as_view(),
        name="user-list-create",
    ),
    path(
        "api/v1/testing/users/<int:pk>/",
        UserDetailView.as_view(),
        name="user-detail",
    ),
    path(
        "api/v1/testing/workorders/",
        WorkOrderListCreateView.as_view(),
        name="workorder-list-create",
    ),
    path(
        "api/v1/testing/workorders/<int:pk>/plan/",
        WorkOrderPlanView.as_view(),
        name="workorder-plan",
    ),
]
