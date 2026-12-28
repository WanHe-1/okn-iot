import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.customers.models import Customer
from apps.workorders.models import WorkOrder

from .models import ControlCommand, TestDevice, TestResult

TOKEN = "pcbtest-token"
INGEST_HEADERS = {"HTTP_X_INGEST_TOKEN": TOKEN}
STATUS_URL = "/api/v1/testing/device-status/"
OVERVIEW_URL = "/api/v1/testing/overview/"
CONTROL_URL = "/api/v1/testing/control/"
RESULTS_URL = "/api/v1/testing/results/"
CUSTOMERS_URL = "/api/v1/testing/customers/"
USERS_URL = "/api/v1/testing/users/"
WORKORDERS_URL = "/api/v1/testing/workorders/"

STATUS_PAYLOAD = {
    "pos": "SZ",
    "cabinet_no": "WH-01",
    "ip": "192.168.1.50",
    "platform": "PCB-A",
    "no": 123,
    "cells": [
        {
            "cellNo": 0,
            "st": "running",
            "dimmtemp": [45.2, 46.1],
            "chambertemp": [25.0, 25.4],
            "dimmPreset": [1, 1, 0, 1],
            "testingItem": "MARCH-C",
        },
        {
            "cellNo": 1,
            "st": "idle",
            "dimmtemp": [40.5],
            "chambertemp": [24.8],
            "dimmPreset": [1, 0],
            "testingItem": "",
        },
    ],
}


@override_settings(
    PCB_INGEST_TOKEN=TOKEN,
    PCB_DEVICE_OFFLINE_SECONDS=15,
)
class PcbTestApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username="admin",
            password="admin-pass",
            role=User.Role.ADMIN,
            is_staff=True,
            is_superuser=True,
        )

    def ingest_status(self, payload=None, token=TOKEN):
        headers = {}
        if token is not None:
            headers["HTTP_X_INGEST_TOKEN"] = token
        return self.client.post(
            STATUS_URL,
            STATUS_PAYLOAD if payload is None else payload,
            format="json",
            **headers,
        )

    def create_order(self, name="内存测试工单"):
        customer = Customer.objects.create(name="测试客户")
        return WorkOrder.objects.create(
            name=name,
            customer=customer,
            creator=self.admin,
        )

    # ---- 设备状态上报 ----

    def test_device_status_requires_token(self):
        self.assertEqual(self.ingest_status(token=None).status_code, 401)
        self.assertEqual(self.ingest_status(token="wrong").status_code, 401)
        self.assertEqual(TestDevice.objects.count(), 0)

    def test_device_status_ingest_registers_and_aggregates(self):
        response = self.ingest_status()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["created"])
        device = TestDevice.objects.get()
        self.assertEqual(device.device_key, "SZ-123")
        self.assertEqual(device.position, "SZ")
        self.assertEqual(device.cabinet_no, "WH-01")
        self.assertEqual(device.ip, "192.168.1.50")
        self.assertEqual(device.platform, "PCB-A")
        self.assertEqual(device.station_no, "123")
        self.assertEqual(device.run_status, "running")
        self.assertEqual(device.current_item, "MARCH-C")
        self.assertEqual(len(device.cells), 2)
        self.assertEqual(device.cells[0]["dimmtemp"], [45.2, 46.1])
        payload = data["device"]
        self.assertTrue(payload["online"])
        self.assertEqual(payload["status"], "online")
        self.assertEqual(payload["run_status_label"], "运行中")
        self.assertIn("45.2", payload["dimm_temperature_text"])
        self.assertIn("Cell 0: 3/4 在位", payload["dimm_present_text"])
        self.assertIn("25", payload["chamber_temperature_text"])
        self.assertEqual(payload["process_status"], "idle")

    def test_device_status_update_uses_source_ip_and_derives_status(self):
        payload = {
            "device_id": "DEV-01",
            "pos": ["SZ", "SZ", "WH"],
            "platform": "X86",
            "no": 7,
            "cells": [
                {"cellNo": 0, "st": "idle", "dimmPreset": [], "testingItem": ""}
            ],
        }
        response = self.ingest_status(payload)
        self.assertEqual(response.status_code, 200)
        device = TestDevice.objects.get(device_key="DEV-01")
        self.assertEqual(device.ip, "127.0.0.1")
        self.assertEqual(device.position, "SZ / SZ / WH")
        self.assertEqual(device.run_status, "idle")
        self.assertEqual(response.json()["device"]["run_status_label"], "空闲")

        payload["cells"][0]["st"] = "die"
        payload["cells"][0]["testingItem"] = "高温老化"
        response = self.ingest_status(payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["created"])
        device.refresh_from_db()
        self.assertEqual(device.run_status, "die")
        self.assertEqual(device.current_item, "高温老化")
        self.assertEqual(TestDevice.objects.count(), 1)

    def test_device_status_invalid_payload(self):
        self.assertEqual(self.ingest_status("bad").status_code, 400)
        bad_cells = dict(STATUS_PAYLOAD, cells="not-a-list")
        self.assertEqual(self.ingest_status(bad_cells).status_code, 400)
        bad_cell = dict(
            STATUS_PAYLOAD,
            cells=[{"cellNo": 0, "dimmtemp": "not-a-list"}],
        )
        self.assertEqual(self.ingest_status(bad_cell).status_code, 400)
        self.assertEqual(TestDevice.objects.count(), 0)

    # ---- 概览与基础资料 ----

    def test_overview_empty(self):
        response = self.client.get(OVERVIEW_URL)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["workorders"], [])
        self.assertEqual(data["devices"], [])
        self.assertEqual(data["results"], [])
        self.assertEqual(data["summary"]["devices"], 0)
        self.assertIn("server_time", data)

    def test_customer_user_workorder_create_and_overview(self):
        response = self.client.post(
            CUSTOMERS_URL, {"name": "华为"}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 201)
        customer_data = response.json()
        self.assertEqual(customer_data["name"], "华为")
        self.assertTrue(customer_data["code"].startswith("CUST-"))

        response = self.client.post(
            USERS_URL,
            {
                "name": "tester1",
                "password": "secret123",
                "phone": "13800000000",
                "email": "tester1@example.com",
                "role": "tester",
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        user_data = response.json()
        self.assertEqual(user_data["username"], "tester1")
        self.assertNotIn("password", user_data)
        user = User.objects.get(username="tester1")
        self.assertTrue(user.check_password("secret123"))
        self.assertEqual(user.role, "tester")

        response = self.client.post(
            WORKORDERS_URL,
            {
                "name": "华为老化测试",
                "customer_id": customer_data["id"],
                "creator_id": user.id,
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        order_data = response.json()
        self.assertTrue(order_data["code"].startswith("WO-"))
        self.assertEqual(order_data["customer"]["name"], "华为")
        self.assertEqual(order_data["creator"]["username"], "tester1")
        self.assertEqual(order_data["status"], "draft")
        self.assertEqual(order_data["status_label"], "待下发")

        overview = self.client.get(OVERVIEW_URL).json()
        self.assertEqual(len(overview["customers"]), 1)
        self.assertEqual(len(overview["users"]), 2)
        self.assertEqual(len(overview["workorders"]), 1)
        self.assertEqual(overview["summary"]["workorders"], 1)

    def test_workorder_plan_upload_download_and_validation(self):
        customer = Customer.objects.create(name="客户A")
        temp_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, temp_dir, ignore_errors=True)
        with override_settings(MEDIA_ROOT=temp_dir):
            bad = SimpleUploadedFile("plan.exe", b"bad", content_type="application/octet-stream")
            response = self.client.post(
                WORKORDERS_URL,
                {
                    "name": "坏计划",
                    "customer_id": customer.id,
                    "plan_file": bad,
                },
                format="multipart",
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("仅支持", response.json()["detail"])

            good = SimpleUploadedFile(
                "plan.pdf", b"%PDF-1.4 test", content_type="application/pdf"
            )
            response = self.client.post(
                WORKORDERS_URL,
                {
                    "name": "好计划",
                    "customer_id": customer.id,
                    "plan_file": good,
                },
                format="multipart",
            )
            self.assertEqual(response.status_code, 201)
            data = response.json()
            self.assertEqual(data["plan_file_name"], "plan.pdf")
            self.assertTrue(data["plan_file"].endswith("/plan/"))

            plan_response = self.client.get(data["plan_file"])
            self.assertEqual(plan_response.status_code, 200)
            content = b"".join(plan_response.streaming_content)
            self.assertEqual(content, b"%PDF-1.4 test")
            plan_response.close()

    def test_workorder_missing_customer(self):
        response = self.client.post(
            WORKORDERS_URL,
            {"name": "缺少客户", "creator_id": self.admin.id},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("客户", response.json()["detail"])

    # ---- 控制流程 ----

    def test_control_full_workflow(self):
        self.ingest_status()
        work_order = self.create_order()
        device = TestDevice.objects.get()

        full = self.client.post(
            CONTROL_URL,
            {
                "action": "dispatch",
                "device_id": device.device_key,
                "work_order_id": work_order.id,
            },
            content_type="application/json",
        )
        self.assertEqual(full.status_code, 200)
        data = full.json()
        self.assertIn("下发", data["message"])
        device.refresh_from_db()
        work_order.refresh_from_db()
        self.assertEqual(device.process_status, "dispatched")
        self.assertEqual(device.work_order_id, work_order.id)
        self.assertFalse(device.memory_confirmed)
        self.assertEqual(work_order.status, "dispatched")
        self.assertEqual(work_order.dispatched_device_id, device.id)
        self.assertEqual(ControlCommand.objects.filter(action="dispatch").count(), 1)

        # 重复下发同一设备被拒绝
        again = self.client.post(
            CONTROL_URL,
            {
                "action": "dispatch",
                "device_id": device.device_key,
                "work_order_id": work_order.id,
            },
            content_type="application/json",
        )
        self.assertEqual(again.status_code, 400)

        # 未确认内存时不能开始
        early = self.client.post(
            CONTROL_URL,
            {"action": "start", "device_id": device.device_key},
            content_type="application/json",
        )
        self.assertEqual(early.status_code, 400)
        self.assertIn("上内存确认", early.json()["detail"])

        confirm = self.client.post(
            CONTROL_URL,
            {"action": "confirm_memory", "device_id": device.device_key},
            content_type="application/json",
        )
        self.assertEqual(confirm.status_code, 200)
        device.refresh_from_db()
        work_order.refresh_from_db()
        self.assertTrue(device.memory_confirmed)
        self.assertEqual(device.process_status, "memory_confirmed")
        self.assertEqual(work_order.status, "memory_confirmed")

        start = self.client.post(
            CONTROL_URL,
            {"action": "start", "device_id": device.device_key},
            content_type="application/json",
        )
        self.assertEqual(start.status_code, 200)
        device.refresh_from_db()
        work_order.refresh_from_db()
        self.assertEqual(device.process_status, "running")
        self.assertEqual(work_order.status, "running")
        self.assertIsNotNone(work_order.started_at)

        abort = self.client.post(
            CONTROL_URL,
            {"action": "abort", "device_id": device.device_key},
            content_type="application/json",
        )
        self.assertEqual(abort.status_code, 200)
        device.refresh_from_db()
        work_order.refresh_from_db()
        self.assertEqual(device.process_status, "aborted")
        self.assertFalse(device.memory_confirmed)
        self.assertEqual(work_order.status, "aborted")
        self.assertIsNotNone(work_order.finished_at)
        self.assertEqual(ControlCommand.objects.count(), 4)

        # 中止后可重新下发同一工单
        redispatch = self.client.post(
            CONTROL_URL,
            {
                "action": "dispatch",
                "device_id": device.device_key,
                "work_order_id": work_order.id,
            },
            content_type="application/json",
        )
        self.assertEqual(redispatch.status_code, 200)

    def test_control_invalid_actions(self):
        self.ingest_status()
        work_order = self.create_order()
        device = TestDevice.objects.get()
        cases = [
            ({"action": "unknown", "device_id": device.device_key}, 400),
            ({"action": "dispatch", "device_id": "NOPE", "work_order_id": work_order.id}, 404),
            ({"action": "dispatch", "device_id": device.device_key}, 400),
            ({"action": "dispatch", "device_id": device.device_key, "work_order_id": 9999}, 404),
            ({"action": "confirm_memory", "device_id": device.device_key}, 400),
            ({"action": "start", "device_id": device.device_key}, 400),
            ({"action": "abort", "device_id": device.device_key}, 400),
        ]
        for payload, expected in cases:
            response = self.client.post(
                CONTROL_URL, payload, content_type="application/json"
            )
            self.assertEqual(response.status_code, expected, payload)

    def test_device_control_poll_and_ack(self):
        self.ingest_status()
        work_order = self.create_order()
        device = TestDevice.objects.get()
        self.client.post(
            CONTROL_URL,
            {
                "action": "dispatch",
                "device_id": device.device_key,
                "work_order_id": work_order.id,
            },
            content_type="application/json",
        )
        poll_url = f"/api/v1/testing/devices/{device.device_key}/control/"
        self.assertEqual(self.client.get(poll_url).status_code, 401)
        poll = self.client.get(poll_url, **INGEST_HEADERS)
        self.assertEqual(poll.status_code, 200)
        commands = poll.json()["commands"]
        self.assertEqual(len(commands), 1)
        command = commands[0]
        self.assertEqual(command["action"], "dispatch")
        self.assertEqual(command["payload"]["work_order_id"], work_order.id)
        self.assertIsNotNone(command["delivered_at"])

        ack_url = poll_url + "ack/"
        ack = self.client.post(
            ack_url,
            {"command_id": command["id"], "status": "acked", "message": "已收到"},
            format="json",
            **INGEST_HEADERS,
        )
        self.assertEqual(ack.status_code, 200)
        self.assertEqual(ack.json()["command"]["status"], "acked")
        self.assertEqual(ack.json()["command"]["message"], "已收到")
        self.assertEqual(
            self.client.get(poll_url, **INGEST_HEADERS).json()["commands"], []
        )

        bad = self.client.post(
            ack_url,
            {"command_id": 99999, "status": "acked"},
            format="json",
            **INGEST_HEADERS,
        )
        self.assertEqual(bad.status_code, 404)

    # ---- 测试结果上传 ----

    def test_results_ingest_by_dimm_and_query(self):
        self.ingest_status()
        work_order = self.create_order()
        device = TestDevice.objects.get()
        payload = {
            "work_order_id": work_order.id,
            "device_id": device.device_key,
            "results": [
                {
                    "cellNo": 0,
                    "dimm_no": "DIMM-0-1",
                    "serial": "SN001",
                    "status": "通过",
                    "testItem": "MARCH-C",
                    "metrics": {"errors": 0, "temperature": 45.2},
                },
                {
                    "cell_no": 0,
                    "slot": "1",
                    "serial_number": "SN002",
                    "result": "failed",
                    "test_item": "MARCH-C",
                    "message": "bit error",
                    "timestamp": "2026-12-28T10:30:00+08:00",
                },
            ],
        }
        response = self.client.post(RESULTS_URL, payload, format="json")
        self.assertEqual(response.status_code, 401)

        response = self.client.post(
            RESULTS_URL, payload, format="json", **INGEST_HEADERS
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 2)
        self.assertEqual(TestResult.objects.count(), 2)
        pass_row = TestResult.objects.get(serial_number="SN001")
        self.assertEqual(pass_row.status, "pass")
        self.assertEqual(pass_row.dimm_no, "DIMM-0-1")
        self.assertEqual(pass_row.cell_no, "0")
        self.assertEqual(pass_row.device_id, device.id)
        self.assertEqual(pass_row.metrics["errors"], 0)
        fail_row = TestResult.objects.get(serial_number="SN002")
        self.assertEqual(fail_row.status, "fail")
        self.assertEqual(fail_row.message, "bit error")
        self.assertEqual(fail_row.test_item, "MARCH-C")

        listing = self.client.get(f"{RESULTS_URL}?work_order_id={work_order.id}")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["total"], 2)
        self.assertEqual(len(listing.json()["results"]), 2)
        overview = self.client.get(OVERVIEW_URL).json()
        self.assertEqual(overview["summary"]["results"], 2)
        self.assertEqual(overview["summary"]["results_passed"], 1)
        self.assertEqual(overview["summary"]["results_failed"], 1)

    def test_results_ingest_single_and_auto_device(self):
        work_order = self.create_order()
        response = self.client.post(
            RESULTS_URL,
            {
                "work_order_id": str(work_order.id),
                "device_id": "NEW-DEV",
                "dimm_no": "2",
                "status": "ok",
            },
            format="json",
            **INGEST_HEADERS,
        )
        self.assertEqual(response.status_code, 201)
        result = TestResult.objects.get()
        self.assertEqual(result.status, "pass")
        self.assertEqual(result.device.device_key, "NEW-DEV")
        self.assertEqual(TestDevice.objects.count(), 1)

    def test_results_ingest_validation(self):
        work_order = self.create_order()
        invalid_cases = [
            {"device_id": "D1", "dimm_no": "1", "status": "pass"},
            {"work_order_id": 9999, "dimm_no": "1", "status": "pass"},
            {"work_order_id": work_order.id, "results": []},
            {"work_order_id": work_order.id, "dimm_no": "1", "status": "weird"},
            {"work_order_id": work_order.id, "status": "pass"},
            {"work_order_id": work_order.id, "dimm_no": "1", "metrics": "bad"},
        ]
        expected = [400, 404, 400, 400, 400, 400]
        for payload, code in zip(invalid_cases, expected):
            response = self.client.post(
                RESULTS_URL, payload, format="json", **INGEST_HEADERS
            )
            self.assertEqual(response.status_code, code, payload)
        self.assertEqual(TestResult.objects.count(), 0)

    def test_results_list_filters_and_limit(self):
        work_order_a = self.create_order("A")
        work_order_b = self.create_order("B")
        TestResult.objects.create(work_order=work_order_a, dimm_no="1", status="pass")
        TestResult.objects.create(work_order=work_order_b, dimm_no="2", status="fail")
        self.assertEqual(
            self.client.get(f"{RESULTS_URL}?work_order_id={work_order_a.id}").json()["total"],
            1,
        )
        self.assertEqual(self.client.get(f"{RESULTS_URL}?limit=1").json()["total"], 2)
        self.assertEqual(
            len(self.client.get(f"{RESULTS_URL}?limit=1").json()["results"]), 1
        )
        self.assertEqual(self.client.get(f"{RESULTS_URL}?work_order_id=x").status_code, 400)

    def test_testing_page_renders(self):
        response = self.client.get("/testing/")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("工单表", html)
        self.assertIn("设备状态表", html)
        self.assertIn("测试结果表", html)
        self.assertIn("下发工单", html)
