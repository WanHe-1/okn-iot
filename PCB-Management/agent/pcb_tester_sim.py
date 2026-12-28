#!/usr/bin/env python3
"""PCB 测试机台模拟器（Linux / Windows 通用，仅 Python 3 标准库）。

功能：
1. 定时向 Django 后端上报测试设备状态（pos / no / cells 等）。
2. 轮询后端控制指令，回执并模拟“下发工单 → 上内存确认 → 开始 / 中止”流程。
3. 测试开始后按内存条上传测试结果（带 work_order_id）。

用于没有真实测试机台时联调 Web 页面与接口；真实机台按 README 中的协议调用
相同的三个接口即可。
"""

import argparse
import json
import logging
import os
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

VERSION = "1.0.0"
LOGGER = logging.getLogger("pcb_tester_sim")


def env(name, default):
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def parse_args():
    parser = argparse.ArgumentParser(
        description="PCB 测试机台模拟器：上报设备状态、响应控制指令并按内存条上传测试结果。"
    )
    parser.add_argument(
        "--backend-url",
        default=env("PCB_BACKEND_URL", "http://127.0.0.1:8000"),
        help="后端地址，默认 http://127.0.0.1:8000",
    )
    parser.add_argument(
        "--token",
        default=env("PCB_INGEST_TOKEN", "pcb-local-dev-token-2026"),
        help="上报令牌（与后端 PCB_INGEST_TOKEN 一致）",
    )
    parser.add_argument(
        "--device-id",
        default=env("PCB_TEST_DEVICE_ID", env("PCB_DEVICE_ID", "SIM-TESTER-01")),
        help="设备标识，默认 SIM-TESTER-01",
    )
    parser.add_argument(
        "--pos",
        default=env("PCB_TEST_POS", env("PCB_LOCATION", "SZ")),
        help="位置，默认 SZ",
    )
    parser.add_argument(
        "--cabinet-no",
        default=env("PCB_TEST_CABINET_NO", "WH-01"),
        help="机柜号，默认 WH-01",
    )
    parser.add_argument(
        "--platform",
        default=env("PCB_TEST_PLATFORM", "SIM-PCB"),
        help="平台，默认 SIM-PCB",
    )
    parser.add_argument(
        "--no",
        dest="station_no",
        default=env("PCB_TEST_STATION_NO", "123"),
        help="站号，默认 123",
    )
    parser.add_argument(
        "--ip",
        default=env("PCB_TEST_IP", ""),
        help="上报的 IP；留空时自动使用本机局域网 IP",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=float(env("PCB_TEST_INTERVAL", "2.0")),
        help="状态上报/指令轮询间隔秒数，默认 2.0",
    )
    parser.add_argument(
        "--result-delay",
        type=float,
        default=float(env("PCB_TEST_RESULT_DELAY", "4.0")),
        help="开始测试后多少秒上传一批内存条测试结果，默认 4.0",
    )
    parser.add_argument(
        "--fail-dimm",
        default=env("PCB_SIM_FAIL_DIMM", ""),
        help="模拟失败的内存条，格式 cell-dimm（例如 1-1），默认全部通过",
    )
    parser.add_argument(
        "--http-timeout",
        type=float,
        default=float(env("PCB_HTTP_TIMEOUT", "5.0")),
        help="HTTP 请求超时秒数，默认 5.0",
    )
    parser.add_argument(
        "--log-level",
        default=env("PCB_LOG_LEVEL", "INFO").upper(),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别，默认 INFO",
    )
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if not args.backend_url.startswith(("http://", "https://")):
        parser.error("--backend-url 必须以 http:// 或 https:// 开头")
    if args.interval <= 0:
        parser.error("--interval 必须大于 0")
    return args


def local_ip():
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


class BackendClient:
    def __init__(self, backend_url, token, timeout):
        self.backend_url = backend_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def request(self, method, path, payload=None):
        url = f"{self.backend_url}{path}"
        data = None
        headers = {
            "Accept": "application/json",
            "X-Ingest-Token": self.token,
        }
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                return response.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"detail": raw or exc.reason}
            detail = body.get("detail") if isinstance(body, dict) else raw
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"无法连接后端 {url}：{exc.reason}") from exc

    def ingest_status(self, payload):
        return self.request("POST", "/api/v1/testing/device-status/", payload)

    def poll_commands(self, device_key):
        path = f"/api/v1/testing/devices/{urllib.parse.quote(device_key, safe='')}/control/"
        return self.request("GET", path)

    def ack_command(self, device_key, command_id, status="acked", message=""):
        path = (
            f"/api/v1/testing/devices/{urllib.parse.quote(device_key, safe='')}"
            "/control/ack/"
        )
        return self.request(
            "POST",
            path,
            {"command_id": command_id, "status": status, "message": message},
        )

    def upload_results(self, payload):
        return self.request("POST", "/api/v1/testing/results/", payload)


class TesterState:
    def __init__(self, args):
        self.device_key = args.device_id
        self.pos = args.pos
        self.cabinet_no = args.cabinet_no
        self.platform = args.platform
        self.station_no = args.station_no
        self.ip = args.ip or local_ip()
        self.phase = "idle"
        self.work_order_id = None
        self.work_order_name = ""
        self.testing_item = ""
        self.started_at = None
        self.results_uploaded = False
        self.tick = 0

        self.cells = [
            {
                "cellNo": 0,
                "st": "idle",
                "dimmtemp": [30.0, 30.0, 30.0, 30.0],
                "chambertemp": [25.0, 25.0],
                "dimmPreset": [0, 0, 0, 0],
                "testingItem": "",
            },
            {
                "cellNo": 1,
                "st": "idle",
                "dimmtemp": [30.0, 30.0, 30.0, 30.0],
                "chambertemp": [25.0, 25.0],
                "dimmPreset": [0, 0, 0, 0],
                "testingItem": "",
            },
        ]

    def set_cells(self, st):
        for cell in self.cells:
            cell["st"] = st
            cell["testingItem"] = self.testing_item if st == "running" else ""

    def set_presence(self, present):
        value = 1 if present else 0
        for cell in self.cells:
            cell["dimmPreset"] = [value, value, value, value]

    def update_temperatures(self):
        self.tick += 1
        if self.phase == "running":
            for cell_index, cell in enumerate(self.cells):
                cell["dimmtemp"] = [
                    round(44.0 + cell_index * 1.5 + ((self.tick + slot) % 5) * 0.4, 1)
                    for slot in range(4)
                ]
                cell["chambertemp"] = [
                    round(24.5 + ((self.tick + index) % 3) * 0.3, 1)
                    for index in range(2)
                ]
        else:
            for cell_index, cell in enumerate(self.cells):
                cell["dimmtemp"] = [
                    round(29.0 + cell_index + slot * 0.2, 1) for slot in range(4)
                ]
                cell["chambertemp"] = [
                    round(24.5 + index * 0.2, 1) for index in range(2)
                ]

    def build_status_payload(self):
        return {
            "device_id": self.device_key,
            "pos": self.pos,
            "cabinet_no": self.cabinet_no,
            "ip": self.ip,
            "platform": self.platform,
            "no": self.station_no,
            "cells": self.cells,
        }

    def apply_command(self, command):
        action = command.get("action")
        payload = command.get("payload") or {}
        if action == "dispatch":
            self.work_order_id = payload.get("work_order_id")
            self.work_order_name = payload.get("work_order_name") or ""
            self.phase = "dispatched"
            self.testing_item = ""
            self.set_presence(False)
            self.set_cells("idle")
            self.started_at = None
            self.results_uploaded = False
        elif action == "confirm_memory":
            self.phase = "memory_confirmed"
            self.set_presence(True)
            self.set_cells("idle")
        elif action == "start":
            self.phase = "running"
            self.testing_item = f"{self.work_order_name or '内存测试'} · MARCH-C"
            self.set_cells("running")
            self.started_at = time.monotonic()
            self.results_uploaded = False
        elif action == "abort":
            self.phase = "aborted"
            self.testing_item = ""
            self.set_cells("idle")
            self.started_at = None
        return f"模拟设备已执行 {command.get('action_label') or action}"

    def build_results_payload(self, fail_dimm):
        results = []
        now = datetime.now(timezone.utc).isoformat()
        for cell in self.cells:
            cell_no = cell["cellNo"]
            for slot in range(2):
                dimm_key = f"{cell_no}-{slot}"
                status = "fail" if fail_dimm == dimm_key else "pass"
                metrics = {
                    "temperature": cell["dimmtemp"][slot] if slot < len(cell["dimmtemp"]) else None,
                    "errors": 1 if status == "fail" else 0,
                    "cycles": 3,
                }
                results.append(
                    {
                        "cell_no": cell_no,
                        "dimm_no": f"C{cell_no}-DIMM{slot}",
                        "serial_number": f"{self.device_key}-C{cell_no}-D{slot}",
                        "status": status,
                        "test_item": self.testing_item,
                        "metrics": metrics,
                        "recorded_at": now,
                    }
                )
        return {
            "work_order_id": self.work_order_id,
            "device_id": self.device_key,
            "results": results,
        }


def run(args):
    state = TesterState(args)
    client = BackendClient(args.backend_url, args.token, args.http_timeout)
    stop_event = threading.Event()

    def handle_signal(signum, _frame):
        LOGGER.info("收到信号 %s，正在退出…", signum)
        stop_event.set()

    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is not None:
            try:
                signal.signal(sig, handle_signal)
            except (ValueError, OSError):
                pass

    LOGGER.info(
        "启动测试机台模拟器：device_id=%s pos=%s cabinet=%s platform=%s no=%s"
        " backend=%s",
        state.device_key,
        state.pos,
        state.cabinet_no,
        state.platform,
        state.station_no,
        args.backend_url,
    )
    last_poll_error = None
    last_status_error = None

    while not stop_event.is_set():
        try:
            status_code, data = client.poll_commands(state.device_key)
            last_poll_error = None
            for command in data.get("commands", []):
                try:
                    message = state.apply_command(command)
                    client.ack_command(
                        state.device_key,
                        command["id"],
                        status="acked",
                        message=message,
                    )
                    LOGGER.info(
                        "已执行控制指令 #%s %s：%s",
                        command["id"],
                        command.get("action"),
                        message,
                    )
                except Exception as exc:  # noqa: BLE001
                    LOGGER.error("执行控制指令 #%s 失败：%s", command.get("id"), exc)
                    try:
                        client.ack_command(
                            state.device_key,
                            command["id"],
                            status="failed",
                            message=str(exc)[:500],
                        )
                    except Exception as ack_exc:  # noqa: BLE001
                        LOGGER.warning("回执失败：%s", ack_exc)
        except Exception as exc:  # noqa: BLE001
            if str(exc) != last_poll_error:
                LOGGER.warning("轮询控制指令失败：%s", exc)
                last_poll_error = str(exc)

        state.update_temperatures()

        if (
            state.phase == "running"
            and not state.results_uploaded
            and state.work_order_id is not None
            and state.started_at is not None
            and time.monotonic() - state.started_at >= args.result_delay
        ):
            try:
                payload = state.build_results_payload(args.fail_dimm)
                _, response = client.upload_results(payload)
                state.results_uploaded = True
                LOGGER.info(
                    "已上传工单 #%s 的 %s 条内存条测试结果",
                    state.work_order_id,
                    response.get("count", len(payload["results"])),
                )
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("上传测试结果失败，将稍后重试：%s", exc)

        try:
            status_code, data = client.ingest_status(state.build_status_payload())
            last_status_error = None
            LOGGER.debug(
                "状态上报成功 HTTP %s，run_status=%s",
                status_code,
                data.get("device", {}).get("run_status"),
            )
        except Exception as exc:  # noqa: BLE001
            if str(exc) != last_status_error:
                LOGGER.warning("状态上报失败：%s", exc)
                last_status_error = str(exc)

        stop_event.wait(args.interval)

    LOGGER.info("测试机台模拟器已退出。")


def main():
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run(args)


if __name__ == "__main__":
    main()
