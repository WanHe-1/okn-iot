from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient

from .models import Device, SensorReading
from .retention import prune_old_readings

INGEST_URL = "/api/v1/telemetry/ingest/"
DEVICE_LIST_URL = "/api/v1/devices/"
TOKEN = "unit-test-token"


@override_settings(
    PCB_INGEST_TOKEN=TOKEN,
    PCB_DEVICE_OFFLINE_SECONDS=15,
    PCB_READING_PAGE_SIZE=60,
    PCB_READING_RETENTION_DAYS=7,
)
class TelemetryApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def ingest(self, payload, token=TOKEN):
        headers = {}
        if token is not None:
            headers["HTTP_X_INGEST_TOKEN"] = token
        return self.client.post(
            INGEST_URL,
            payload,
            format="json",
            **headers,
        )

    def test_ingest_rejects_missing_or_wrong_token(self):
        response = self.ingest({"device_id": "PCB-LINUX-01"}, token=None)
        self.assertEqual(response.status_code, 401)

        response = self.ingest({"device_id": "PCB-LINUX-01"}, token="wrong")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(Device.objects.count(), 0)

    @override_settings(PCB_INGEST_TOKEN="")
    def test_ingest_rejects_when_server_token_not_configured(self):
        response = self.ingest({"device_id": "PCB-LINUX-01"})
        self.assertEqual(response.status_code, 503)

    def test_bearer_token_is_accepted(self):
        response = self.client.post(
            INGEST_URL,
            {"device_id": "PCB-LINUX-01"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {TOKEN}",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Device.objects.filter(device_id="PCB-LINUX-01").exists())

    def test_heartbeat_registers_device_and_marks_online(self):
        response = self.ingest(
            {
                "device_id": "PCB-LINUX-01",
                "device_name": "一号测试台",
                "location": "A 车间",
            }
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["reading_id"])
        self.assertTrue(response.data["online"])

        device = Device.objects.get(device_id="PCB-LINUX-01")
        self.assertEqual(device.name, "一号测试台")
        self.assertEqual(device.location, "A 车间")
        self.assertEqual(device.last_ip, "127.0.0.1")
        self.assertIsNotNone(device.last_seen)

        response = self.client.get(DEVICE_LIST_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 1)
        self.assertEqual(response.data["online"], 1)
        self.assertEqual(response.data["offline"], 0)

        item = response.data["devices"][0]
        self.assertEqual(item["device_id"], "PCB-LINUX-01")
        self.assertTrue(item["online"])
        self.assertEqual(item["status"], "online")
        self.assertEqual(item["status_label"], "在线")

    def test_ingest_metrics_creates_reading_and_detail_returns_data(self):
        response = self.ingest(
            {
                "device_id": "PCB-LINUX-02",
                "timestamp": "2026-12-28T10:00:00+08:00",
                "metrics": {
                    "temperature": 36.5,
                    "humidity": 55.2,
                    "board_revision": "Rev.B",
                },
            }
        )
        self.assertEqual(response.status_code, 201)
        self.assertIsNotNone(response.data["reading_id"])

        reading = SensorReading.objects.get(device__device_id="PCB-LINUX-02")
        self.assertEqual(reading.metrics["temperature"], 36.5)
        self.assertEqual(reading.metrics["board_revision"], "Rev.B")

        response = self.client.get(f"{DEVICE_LIST_URL}PCB-LINUX-02/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["device"]["device_id"], "PCB-LINUX-02")

        latest = response.data["latest"]
        self.assertEqual(latest["metrics"]["temperature"], 36.5)
        self.assertEqual(
            parse_datetime(latest["recorded_at"]),
            parse_datetime("2026-12-28T02:00:00+00:00"),
        )

        catalog = response.data["catalog"]
        self.assertEqual(catalog["temperature"], {"label": "温度", "unit": "°C"})
        self.assertEqual(
            catalog["board_revision"],
            {"label": "board_revision", "unit": ""},
        )
        self.assertEqual(len(response.data["readings"]), 1)

    def test_repeated_ingest_without_metrics_only_updates_heartbeat(self):
        payload = {"device_id": "PCB-LINUX-03"}
        self.ingest(payload)
        self.ingest(payload)
        self.assertEqual(Device.objects.count(), 1)
        self.assertEqual(SensorReading.objects.count(), 0)

    def test_device_offline_after_timeout(self):
        self.ingest({"device_id": "PCB-LINUX-01"})
        old_seen = timezone.now() - timedelta(seconds=16)
        Device.objects.filter(device_id="PCB-LINUX-01").update(last_seen=old_seen)

        response = self.client.get(DEVICE_LIST_URL)
        item = response.data["devices"][0]
        self.assertFalse(item["online"])
        self.assertEqual(item["status"], "offline")
        self.assertEqual(item["status_label"], "离线")
        self.assertEqual(response.data["offline"], 1)

        detail = self.client.get(f"{DEVICE_LIST_URL}PCB-LINUX-01/")
        self.assertFalse(detail.data["device"]["online"])

    def test_disabled_device_is_reported_as_disabled(self):
        self.ingest({"device_id": "PCB-LINUX-01"})
        Device.objects.filter(device_id="PCB-LINUX-01").update(is_active=False)

        response = self.client.get(DEVICE_LIST_URL)
        item = response.data["devices"][0]
        self.assertFalse(item["online"])
        self.assertEqual(item["status"], "disabled")
        self.assertEqual(item["status_label"], "已停用")

    def test_ingest_validation_errors(self):
        invalid_payloads = [
            {},
            {"device_id": ""},
            {"device_id": "bad/id"},
            {"device_id": "PCB-LINUX-01", "metrics": ["temperature"]},
            {"device_id": "PCB-LINUX-01", "metrics": {"nested": {"a": 1}}},
            {"device_id": "PCB-LINUX-01", "metrics": {"temperature": "x" * 201}},
            {"device_id": "PCB-LINUX-01", "timestamp": "not-a-time"},
            {"device_id": "PCB-LINUX-01", "device_name": 123},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.ingest(payload)
                self.assertEqual(response.status_code, 400)
                self.assertIn("detail", response.data)

        self.assertEqual(Device.objects.count(), 0)
        self.assertEqual(SensorReading.objects.count(), 0)

    def test_empty_metrics_is_treated_as_heartbeat(self):
        response = self.ingest({"device_id": "PCB-LINUX-01", "metrics": {}})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["reading_id"])
        self.assertEqual(SensorReading.objects.count(), 0)

    def test_detail_limit_and_ordering(self):
        base_time = timezone.now() - timedelta(minutes=10)
        for index in range(5):
            self.ingest(
                {
                    "device_id": "PCB-LINUX-01",
                    "timestamp": (base_time + timedelta(seconds=index)).isoformat(),
                    "metrics": {"temperature": 30 + index},
                }
            )

        response = self.client.get(f"{DEVICE_LIST_URL}PCB-LINUX-01/?limit=2")
        self.assertEqual(response.status_code, 200)
        readings = response.data["readings"]
        self.assertEqual(len(readings), 2)
        self.assertEqual(readings[0]["metrics"]["temperature"], 34)
        self.assertEqual(readings[1]["metrics"]["temperature"], 33)
        self.assertEqual(response.data["latest"]["metrics"]["temperature"], 34)

        bad = self.client.get(f"{DEVICE_LIST_URL}PCB-LINUX-01/?limit=abc")
        self.assertEqual(bad.status_code, 400)

    def test_detail_unknown_device_returns_404(self):
        response = self.client.get(f"{DEVICE_LIST_URL}NO-SUCH-DEVICE/")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data["detail"], "设备不存在。")

    def test_delete_device_removes_device_and_readings(self):
        self.ingest(
            {
                "device_id": "PCB-LINUX-01",
                "metrics": {"temperature": 36.5},
            }
        )
        self.assertEqual(Device.objects.filter(device_id="PCB-LINUX-01").count(), 1)
        self.assertEqual(SensorReading.objects.count(), 1)

        response = self.client.delete(f"{DEVICE_LIST_URL}PCB-LINUX-01/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["deleted"], "PCB-LINUX-01")
        self.assertEqual(Device.objects.filter(device_id="PCB-LINUX-01").count(), 0)
        self.assertEqual(SensorReading.objects.count(), 0)

        again = self.client.delete(f"{DEVICE_LIST_URL}PCB-LINUX-01/")
        self.assertEqual(again.status_code, 404)

    def test_deleted_device_cannot_be_re_registered(self):
        self.ingest({"device_id": "PCB-LINUX-01"})
        self.client.delete(f"{DEVICE_LIST_URL}PCB-LINUX-01/")

        response = self.ingest({"device_id": "PCB-LINUX-01"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Device.objects.filter(device_id="PCB-LINUX-01").count(), 0)

    def test_dashboard_and_device_pages_render(self):
        self.ingest({"device_id": "PCB-LINUX-01"})

        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "设备机台监控")
        self.assertContains(dashboard, "device-grid")

        detail = self.client.get("/devices/PCB-LINUX-01/")
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "PCB-LINUX-01")
        self.assertContains(detail, "trend-chart")


class ReadingRetentionTests(TestCase):
    def test_prune_old_readings(self):
        device = Device.objects.create(device_id="PCB-LINUX-01")
        old = SensorReading.objects.create(
            device=device,
            recorded_at=timezone.now() - timedelta(days=10),
            metrics={"temperature": 20},
        )
        fresh = SensorReading.objects.create(
            device=device,
            recorded_at=timezone.now(),
            metrics={"temperature": 25},
        )
        SensorReading.objects.filter(pk=old.pk).update(
            received_at=timezone.now() - timedelta(days=10)
        )

        deleted = prune_old_readings(days=7)

        self.assertEqual(deleted, 1)
        self.assertFalse(SensorReading.objects.filter(pk=old.pk).exists())
        self.assertTrue(SensorReading.objects.filter(pk=fresh.pk).exists())

    def test_prune_management_command(self):
        stdout = StringIO()
        call_command("prune_readings", "--days", "7", stdout=stdout)
        self.assertIn("已清理", stdout.getvalue())
