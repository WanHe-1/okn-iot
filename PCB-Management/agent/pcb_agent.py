#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PCB 传感器数据采集代理（Linux 采集机）。

职责：
1. 通过网口读取 PCB 传感器数据（支持 TCP 客户端、UDP 监听和内置模拟器）。
2. 在本机提供 HTTP 接口输出当前状态和最新数据（默认端口 8081）。
3. 定时把心跳和采样数据上报给局域网内的 Django 后端。

只依赖 Python 3 标准库，Linux 上无需 pip 安装任何包即可运行。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import re
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

AGENT_VERSION = "1.0.0"
INGEST_PATH = "/api/v1/telemetry/ingest/"
DEVICE_ID_RE = re.compile(r"^(?=.*[A-Za-z0-9])[A-Za-z0-9_.-]{1,64}$")
SENSOR_MODES = ("simulate", "tcp", "udp")

logger = logging.getLogger("pcb_agent")


def now_iso() -> str:
    """本地时区的 ISO 8601 时间，带时区偏移。"""

    return datetime.now().astimezone().isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


@dataclass
class AgentConfig:
    device_id: str
    backend_url: str
    ingest_token: str
    device_name: str = ""
    location: str = ""
    sensor_mode: str = "simulate"
    sensor_host: str = "127.0.0.1"
    sensor_port: int = 9000
    listen_host: str = "0.0.0.0"
    listen_port: int = 8081
    push_interval: float = 2.0
    sensor_timeout: float = 10.0
    reconnect_interval: float = 2.0
    http_timeout: float = 5.0

    @property
    def ingest_url(self) -> str:
        return f"{self.backend_url.rstrip('/')}{INGEST_PATH}"


def parse_args(argv=None) -> Tuple[AgentConfig, str]:
    parser = argparse.ArgumentParser(
        description="PCB 传感器 Linux 采集代理：读取网口传感器数据并上报 Django 后端。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--device-id",
        default=os.environ.get("PCB_DEVICE_ID", "DIMM5600-01"),
        help="采集机/设备编号，前端页面显示该编号（环境变量 PCB_DEVICE_ID）",
    )
    parser.add_argument(
        "--device-name",
        default=os.environ.get("PCB_DEVICE_NAME", "5600-01"),
        help="设备名称，首次上报时写入后端（环境变量 PCB_DEVICE_NAME）",
    )
    parser.add_argument(
        "--location",
        default=os.environ.get("PCB_LOCATION", ""),
        help="安装位置，首次上报时写入后端（环境变量 PCB_LOCATION）",
    )
    parser.add_argument(
        "--backend-url",
        default=os.environ.get("PCB_BACKEND_URL", "http://127.0.0.1:8000"),
        help="Django 后端地址（环境变量 PCB_BACKEND_URL）",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("PCB_INGEST_TOKEN", "pcb-local-dev-token-2026"),
        help="上报令牌，需与后端 PCB_INGEST_TOKEN 一致（建议用环境变量 PCB_INGEST_TOKEN）",
    )
    parser.add_argument(
        "--sensor-mode",
        default=os.environ.get("PCB_SENSOR_MODE", "simulate"),
        help="传感器读取模式：simulate / tcp / udp（环境变量 PCB_SENSOR_MODE）",
    )
    parser.add_argument(
        "--sensor-host",
        default=os.environ.get("PCB_SENSOR_HOST") or None,
        help="tcp 模式为传感器 IP；udp 模式为本机监听地址，默认 0.0.0.0（环境变量 PCB_SENSOR_HOST）",
    )
    parser.add_argument(
        "--sensor-port",
        type=int,
        default=int(os.environ.get("PCB_SENSOR_PORT", "9000")),
        help="传感器端口：tcp 模式连接该端口，udp 模式监听该端口（环境变量 PCB_SENSOR_PORT）",
    )
    parser.add_argument(
        "--listen-host",
        default=os.environ.get("PCB_LISTEN_HOST", "0.0.0.0"),
        help="本机 HTTP 接口监听地址（环境变量 PCB_LISTEN_HOST）",
    )
    parser.add_argument(
        "--listen-port",
        type=int,
        default=int(os.environ.get("PCB_LISTEN_PORT", "8081")),
        help="本机 HTTP 接口端口（环境变量 PCB_LISTEN_PORT）",
    )
    parser.add_argument(
        "--push-interval",
        type=float,
        default=float(os.environ.get("PCB_PUSH_INTERVAL", "2.0")),
        help="向后端上报的间隔秒数，同时也是采集心跳间隔（环境变量 PCB_PUSH_INTERVAL）",
    )
    parser.add_argument(
        "--sensor-timeout",
        type=float,
        default=float(os.environ.get("PCB_SENSOR_TIMEOUT", "10.0")),
        help="连接传感器超时 / UDP 无数据判定断开的秒数（环境变量 PCB_SENSOR_TIMEOUT）",
    )
    parser.add_argument(
        "--reconnect-interval",
        type=float,
        default=float(os.environ.get("PCB_RECONNECT_INTERVAL", "2.0")),
        help="传感器断开后的重连间隔秒数（环境变量 PCB_RECONNECT_INTERVAL）",
    )
    parser.add_argument(
        "--http-timeout",
        type=float,
        default=float(os.environ.get("PCB_HTTP_TIMEOUT", "5.0")),
        help="上报后端请求的超时秒数（环境变量 PCB_HTTP_TIMEOUT）",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("PCB_LOG_LEVEL", "INFO"),
        help="日志级别：DEBUG / INFO / WARNING / ERROR（环境变量 PCB_LOG_LEVEL）",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {AGENT_VERSION}",
    )

    args = parser.parse_args(argv)

    device_id = args.device_id.strip()
    if not DEVICE_ID_RE.fullmatch(device_id):
        parser.error(
            "device-id 只能包含字母、数字、下划线、短横线和点，长度 1-64，且至少包含一个字母或数字。"
        )

    ingest_token = args.token.strip()
    if not ingest_token:
        parser.error("token 不能为空，请通过 --token 或环境变量 PCB_INGEST_TOKEN 设置。")

    backend_url = args.backend_url.strip().rstrip("/")
    if not (backend_url.startswith("http://") or backend_url.startswith("https://")):
        parser.error("backend-url 必须以 http:// 或 https:// 开头。")

    sensor_mode = args.sensor_mode.strip().lower()
    if sensor_mode not in SENSOR_MODES:
        parser.error(f"sensor-mode 必须是 {', '.join(SENSOR_MODES)} 之一。")

    sensor_host = args.sensor_host or (
        "0.0.0.0" if sensor_mode == "udp" else "127.0.0.1"
    )

    for name, port in (
        ("sensor-port", args.sensor_port),
        ("listen-port", args.listen_port),
    ):
        if not 1 <= port <= 65535:
            parser.error(f"{name} 必须在 1-65535 之间。")

    if args.push_interval <= 0:
        parser.error("push-interval 必须大于 0。")
    if args.sensor_timeout <= 0:
        parser.error("sensor-timeout 必须大于 0。")
    if args.reconnect_interval <= 0:
        parser.error("reconnect-interval 必须大于 0。")
    if args.http_timeout <= 0:
        parser.error("http-timeout 必须大于 0。")

    config = AgentConfig(
        device_id=device_id,
        backend_url=backend_url,
        ingest_token=ingest_token,
        device_name=args.device_name.strip()[:100],
        location=args.location.strip()[:120],
        sensor_mode=sensor_mode,
        sensor_host=sensor_host.strip(),
        sensor_port=args.sensor_port,
        listen_host=args.listen_host.strip(),
        listen_port=args.listen_port,
        push_interval=args.push_interval,
        sensor_timeout=args.sensor_timeout,
        reconnect_interval=args.reconnect_interval,
        http_timeout=args.http_timeout,
    )
    return config, args.log_level.strip().upper()


# ---------------------------------------------------------------------------
# 传感器数据解析
# ---------------------------------------------------------------------------


def _parse_key_values(text: str) -> Optional[Dict[str, Any]]:
    """解析 ``temperature=36.5,humidity=55`` 这类简单的键值对文本。"""

    if "=" not in text:
        return None

    result: Dict[str, Any] = {}
    for part in re.split(r"[,;\s]+", text):
        if "=" not in part:
            continue
        raw_key, raw_value = part.split("=", 1)
        key = raw_key.strip()
        raw_value = raw_value.strip()
        if not key:
            continue

        if re.fullmatch(r"[+-]?\d+", raw_value):
            result[key] = int(raw_value)
            continue

        try:
            number = float(raw_value)
        except ValueError:
            result[key] = raw_value[:200]
        else:
            result[key] = number if math.isfinite(number) else raw_value[:200]

    return result or None


def parse_sensor_line(line: str) -> Optional[Dict[str, Any]]:
    """把一行传感器数据解析为指标字典；无法解析时返回 None。

    支持：
    - JSON 对象：``{"temperature": 36.5, "humidity": 55.2}``
    - 带 metrics 字段的 JSON 对象：``{"metrics": {"temperature": 36.5}}``
    - 键值对文本：``temperature=36.5,humidity=55.2``
    """

    text = (line or "").strip()
    if not text:
        return None

    data: Any
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return _parse_key_values(text)

    if not isinstance(data, dict):
        return None
    if isinstance(data.get("metrics"), dict):
        data = data["metrics"]

    cleaned: Dict[str, Any] = {}
    for raw_key, value in data.items():
        if not isinstance(raw_key, str):
            continue
        key = raw_key.strip()
        if not key:
            continue

        if value is None or isinstance(value, bool):
            cleaned[key] = value
        elif isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                continue
            cleaned[key] = value
        elif isinstance(value, str):
            cleaned[key] = value[:200]

    return cleaned or None


# ---------------------------------------------------------------------------
# 模拟传感器（没有真实硬件时用于联调 / 演示）
# ---------------------------------------------------------------------------


class SimulatedSensor:
    def __init__(self, seed: Optional[int] = None):
        self._rng = random.Random(seed)
        self._started = time.monotonic()

    def sample(self) -> Dict[str, Any]:
        elapsed = time.monotonic() - self._started
        noise = self._rng.uniform

        return {
            "temperature": round(
                36.4
                + 1.7 * math.sin(elapsed / 14.0)
                + 0.25 * math.sin(elapsed / 3.1)
                + noise(-0.08, 0.08),
                2,
            ),
            "humidity": round(
                54.0 + 5.5 * math.sin(elapsed / 19.0 + 1.1) + noise(-0.3, 0.3),
                1,
            ),
            "pressure": round(
                101.2 + 0.35 * math.sin(elapsed / 25.0) + noise(-0.04, 0.04),
                2,
            ),
            "voltage": round(
                3.30 + 0.035 * math.sin(elapsed / 9.0) + noise(-0.004, 0.004),
                3,
            ),
            "current": round(
                0.86
                + 0.075 * math.sin(elapsed / 7.5 + 0.5)
                + noise(-0.01, 0.01),
                3,
            ),
        }


# ---------------------------------------------------------------------------
# 共享状态
# ---------------------------------------------------------------------------


class SensorState:
    def __init__(self):
        self._lock = threading.Lock()
        self._latest_metrics: Optional[Dict[str, Any]] = None
        self._frame_at: Optional[str] = None
        self._frame_seq = 0
        self._sensor_connected = False
        self._last_error = ""
        self._frames_received = 0
        self._invalid_frames = 0

    def update_reading(self, metrics: Dict[str, Any], received_at: Optional[str] = None):
        if not metrics:
            return
        with self._lock:
            self._latest_metrics = dict(metrics)
            self._frame_at = received_at or now_iso()
            self._frame_seq += 1
            self._frames_received += 1
            self._sensor_connected = True
            self._last_error = ""

    def set_connection(self, connected: bool, error: str = ""):
        with self._lock:
            self._sensor_connected = connected
            if error:
                self._last_error = error
            elif connected:
                self._last_error = ""

    def record_invalid_frame(self, error: str):
        with self._lock:
            self._invalid_frames += 1
            self._last_error = error

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "latest_metrics": (
                    dict(self._latest_metrics)
                    if self._latest_metrics is not None
                    else None
                ),
                "frame_at": self._frame_at,
                "frame_seq": self._frame_seq,
                "sensor_connected": self._sensor_connected,
                "last_error": self._last_error,
                "frames_received": self._frames_received,
                "invalid_frames": self._invalid_frames,
            }


class RuntimeStatus:
    def __init__(self):
        self._lock = threading.Lock()
        self.started_at = now_iso()
        self._started_monotonic = time.monotonic()
        self.last_push_ok: Optional[bool] = None
        self.last_push_at: Optional[str] = None
        self.last_push_error = ""

    def record_push(self, ok: bool, error: str = ""):
        with self._lock:
            self.last_push_ok = ok
            self.last_push_at = now_iso()
            self.last_push_error = "" if ok else (error or "未知错误")

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "started_at": self.started_at,
                "uptime_seconds": round(time.monotonic() - self._started_monotonic, 1),
                "last_push_ok": self.last_push_ok,
                "last_push_at": self.last_push_at,
                "last_push_error": self.last_push_error,
            }


# ---------------------------------------------------------------------------
# 传感器读取线程
# ---------------------------------------------------------------------------


class TcpSensorReader(threading.Thread):
    """连接 TCP 传感器，按行读取 JSON / 键值对数据。"""

    def __init__(self, config: AgentConfig, state: SensorState, stop_event: threading.Event):
        super().__init__(name="sensor-tcp-reader", daemon=True)
        self.config = config
        self.state = state
        self.stop_event = stop_event

    def run(self):
        config = self.config
        endpoint = f"{config.sensor_host}:{config.sensor_port}"

        while not self.stop_event.is_set():
            sock: Optional[socket.socket] = None
            try:
                sock = socket.create_connection(
                    (config.sensor_host, config.sensor_port),
                    timeout=config.sensor_timeout,
                )
                sock.settimeout(0.5)
                logger.info("已连接 TCP 传感器 %s", endpoint)
                self.state.set_connection(True)

                buffer = b""
                while not self.stop_event.is_set():
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        continue

                    if not chunk:
                        raise ConnectionError("传感器关闭了 TCP 连接")

                    buffer += chunk
                    while b"\n" in buffer:
                        raw_line, buffer = buffer.split(b"\n", 1)
                        self._handle_line(raw_line)

                    if len(buffer) > 65536:
                        buffer = b""
                        self.state.record_invalid_frame("传感器数据行过长，已丢弃")

            except (OSError, ConnectionError) as exc:
                self.state.set_connection(False, f"TCP 传感器连接异常：{exc}")
                if not self.stop_event.is_set():
                    logger.warning(
                        "TCP 传感器 %s 连接失败或断开：%s；%.1f 秒后重连",
                        endpoint,
                        exc,
                        config.reconnect_interval,
                    )
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

            if not self.stop_event.is_set():
                self.stop_event.wait(config.reconnect_interval)

    def _handle_line(self, raw_line: bytes):
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line:
            return

        metrics = parse_sensor_line(line)
        if metrics:
            self.state.update_reading(metrics)
        else:
            self.state.record_invalid_frame("无法解析 TCP 传感器数据帧")


class UdpSensorReader(threading.Thread):
    """监听 UDP 端口，接收传感器发来的数据包。"""

    def __init__(self, config: AgentConfig, state: SensorState, stop_event: threading.Event):
        super().__init__(name="sensor-udp-reader", daemon=True)
        self.config = config
        self.state = state
        self.stop_event = stop_event

    def run(self):
        config = self.config
        endpoint = f"{config.sensor_host}:{config.sensor_port}"

        while not self.stop_event.is_set():
            sock: Optional[socket.socket] = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((config.sensor_host, config.sensor_port))
                sock.settimeout(0.5)
                logger.info("已监听 UDP 传感器数据 %s", endpoint)
                self.state.set_connection(True)

                last_packet_at = time.monotonic()

                while not self.stop_event.is_set():
                    try:
                        data, address = sock.recvfrom(65535)
                    except socket.timeout:
                        if (
                            time.monotonic() - last_packet_at > config.sensor_timeout
                        ):
                            self.state.set_connection(
                                False,
                                f"超过 {config.sensor_timeout:g} 秒未收到 UDP 传感器数据",
                            )
                        continue

                    last_packet_at = time.monotonic()
                    self._handle_datagram(data, address)

            except OSError as exc:
                self.state.set_connection(False, f"UDP 监听异常：{exc}")
                if not self.stop_event.is_set():
                    logger.warning(
                        "UDP 监听 %s 失败：%s；%.1f 秒后重试",
                        endpoint,
                        exc,
                        config.reconnect_interval,
                    )
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

            if not self.stop_event.is_set():
                self.stop_event.wait(config.reconnect_interval)

    def _handle_datagram(self, data: bytes, address):
        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            return

        parsed_any = False
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            metrics = parse_sensor_line(line)
            if metrics:
                self.state.update_reading(metrics)
                parsed_any = True

        if not parsed_any:
            self.state.record_invalid_frame(
                f"无法解析来自 {address[0]}:{address[1]} 的 UDP 数据包"
            )


# ---------------------------------------------------------------------------
# 后台上报
# ---------------------------------------------------------------------------


def post_ingest(
    config: AgentConfig, payload: Dict[str, Any]
) -> Tuple[bool, str]:
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    request = urllib.request.Request(
        config.ingest_url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "X-Ingest-Token": config.ingest_token,
            "User-Agent": f"pcb-linux-agent/{AGENT_VERSION}",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=config.http_timeout) as response:
            response.read(4096)
        return True, ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw_body = exc.read(2048).decode("utf-8", errors="replace")
            parsed = json.loads(raw_body)
            if isinstance(parsed, dict):
                detail = str(parsed.get("detail") or raw_body)
            else:
                detail = raw_body
        except (ValueError, OSError):
            detail = ""

        message = f"HTTP {exc.code}"
        if exc.code in (401, 403):
            message += "（采集令牌无效，请检查 PCB_INGEST_TOKEN）"
        elif exc.code == 404:
            message += "（上报地址不存在，请检查 PCB_BACKEND_URL）"
        if detail:
            message += f"：{detail[:200]}"
        return False, message
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, f"无法连接后端：{exc}"


def build_ingest_payload(
    config: AgentConfig,
    include_metrics: bool,
    metrics: Optional[Dict[str, Any]],
    recorded_at: Optional[str],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "device_id": config.device_id,
        "timestamp": recorded_at if include_metrics and recorded_at else now_iso(),
    }
    if config.device_name:
        payload["device_name"] = config.device_name
    if config.location:
        payload["location"] = config.location
    if include_metrics and metrics:
        payload["metrics"] = metrics
    return payload


def push_loop(
    config: AgentConfig,
    state: SensorState,
    runtime: RuntimeStatus,
    stop_event: threading.Event,
    simulator: Optional[SimulatedSensor] = None,
):
    last_sent_seq = -1
    has_succeeded = False
    consecutive_failures = 0

    while not stop_event.is_set():
        if simulator is not None:
            state.update_reading(simulator.sample())

        snapshot = state.snapshot()
        include_metrics = (
            snapshot["latest_metrics"] is not None
            and snapshot["frame_seq"] > last_sent_seq
        )
        payload = build_ingest_payload(
            config=config,
            include_metrics=include_metrics,
            metrics=snapshot["latest_metrics"],
            recorded_at=snapshot["frame_at"],
        )

        ok, error = post_ingest(config, payload)
        runtime.record_push(ok, error)

        if ok:
            if not has_succeeded:
                logger.info("首次上报成功：%s", config.ingest_url)
                has_succeeded = True
            elif consecutive_failures > 0:
                logger.info("已恢复向后端上报：%s", config.ingest_url)
            consecutive_failures = 0
            if include_metrics:
                last_sent_seq = snapshot["frame_seq"]
        else:
            consecutive_failures += 1
            if consecutive_failures == 1 or consecutive_failures % 15 == 0:
                logger.warning(
                    "上报失败（连续第 %d 次）：%s", consecutive_failures, error
                )

        stop_event.wait(config.push_interval)


# ---------------------------------------------------------------------------
# 本机 HTTP 接口（接口输出）
# ---------------------------------------------------------------------------


def build_status_payload(
    config: AgentConfig, state: SensorState, runtime: RuntimeStatus
) -> Dict[str, Any]:
    sensor = state.snapshot()
    run = runtime.snapshot()
    return {
        "agent_version": AGENT_VERSION,
        "device_id": config.device_id,
        "device_name": config.device_name,
        "location": config.location,
        "sensor_mode": config.sensor_mode,
        "sensor_host": config.sensor_host,
        "sensor_port": config.sensor_port,
        "sensor_connected": sensor["sensor_connected"],
        "sensor_last_frame_at": sensor["frame_at"],
        "sensor_last_error": sensor["last_error"],
        "frames_received": sensor["frames_received"],
        "invalid_frames": sensor["invalid_frames"],
        "backend_url": config.backend_url,
        "ingest_url": config.ingest_url,
        "push_interval_seconds": config.push_interval,
        "started_at": run["started_at"],
        "uptime_seconds": run["uptime_seconds"],
        "last_push_ok": run["last_push_ok"],
        "last_push_at": run["last_push_at"],
        "last_push_error": run["last_push_error"],
    }


class AgentHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        handler_class,
        config: AgentConfig,
        state: SensorState,
        runtime: RuntimeStatus,
    ):
        self.config = config
        self.state = state
        self.runtime = runtime
        super().__init__(server_address, handler_class)


class AgentRequestHandler(BaseHTTPRequestHandler):
    server_version = f"PCBAgent/{AGENT_VERSION}"
    protocol_version = "HTTP/1.1"

    def _send_json(self, status_code: int, payload: Dict[str, Any]):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def do_GET(self):
        server: AgentHTTPServer = self.server  # type: ignore[assignment]
        config = server.config
        state = server.state
        runtime = server.runtime

        path = urlsplit(self.path).path.rstrip("/") or "/"

        if path == "/":
            self._send_json(
                200,
                {
                    "name": "PCB Linux Agent",
                    "version": AGENT_VERSION,
                    "device_id": config.device_id,
                    "endpoints": {
                        "/health": "进程存活检查",
                        "/api/status": "采集代理与后端上报状态",
                        "/api/latest": "最新一次传感器数据",
                    },
                },
            )
            return

        if path == "/health":
            run = runtime.snapshot()
            self._send_json(
                200,
                {
                    "status": "ok",
                    "device_id": config.device_id,
                    "time": now_iso(),
                    "uptime_seconds": run["uptime_seconds"],
                },
            )
            return

        if path == "/api/status":
            self._send_json(200, build_status_payload(config, state, runtime))
            return

        if path == "/api/latest":
            sensor = state.snapshot()
            if sensor["latest_metrics"] is None:
                self._send_json(
                    503,
                    {
                        "detail": "尚未采集到传感器数据。",
                        "device_id": config.device_id,
                        "sensor_connected": sensor["sensor_connected"],
                        "sensor_last_error": sensor["last_error"],
                    },
                )
                return

            self._send_json(
                200,
                {
                    "device_id": config.device_id,
                    "recorded_at": sensor["frame_at"],
                    "metrics": sensor["latest_metrics"],
                    "sensor_connected": sensor["sensor_connected"],
                    "sensor_last_error": sensor["last_error"],
                },
            )
            return

        self._send_json(404, {"detail": "接口不存在。"})

    def log_message(self, fmt, *args):
        logger.debug("local http: " + fmt, *args)


def create_http_server(
    config: AgentConfig, state: SensorState, runtime: RuntimeStatus
) -> AgentHTTPServer:
    return AgentHTTPServer(
        (config.listen_host, config.listen_port),
        AgentRequestHandler,
        config,
        state,
        runtime,
    )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    config, log_level = parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stop_event = threading.Event()

    def handle_signal(signum, _frame):
        logger.info("收到退出信号 %s，正在停止采集代理…", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_signal)

    state = SensorState()
    runtime = RuntimeStatus()
    simulator: Optional[SimulatedSensor] = None
    reader: Optional[threading.Thread] = None

    logger.info(
        "PCB 采集代理 v%s 启动：device_id=%s，模式=%s，后端=%s",
        AGENT_VERSION,
        config.device_id,
        config.sensor_mode,
        config.ingest_url,
    )

    if config.sensor_mode == "simulate":
        simulator = SimulatedSensor()
        state.set_connection(True)
        logger.info("使用内置模拟传感器（simulate 模式），将生成温度/湿度/气压/电压/电流数据。")
    elif config.sensor_mode == "tcp":
        reader = TcpSensorReader(config, state, stop_event)
        reader.start()
        logger.info("传感器读取方式：TCP 客户端，连接 %s:%s", config.sensor_host, config.sensor_port)
    elif config.sensor_mode == "udp":
        reader = UdpSensorReader(config, state, stop_event)
        reader.start()
        logger.info("传感器读取方式：UDP 监听 %s:%s", config.sensor_host, config.sensor_port)

    try:
        http_server = create_http_server(config, state, runtime)
    except OSError as exc:
        logger.error(
            "无法启动本地接口 %s:%s：%s", config.listen_host, config.listen_port, exc
        )
        stop_event.set()
        if reader is not None:
            reader.join(timeout=2)
        return 1

    http_thread = threading.Thread(
        target=http_server.serve_forever,
        kwargs={"poll_interval": 0.2},
        name="local-http",
        daemon=True,
    )
    http_thread.start()
    logger.info(
        "本地接口已启动：http://%s:%s/ （可用接口：/health、/api/status、/api/latest）",
        config.listen_host,
        config.listen_port,
    )

    try:
        push_loop(config, state, runtime, stop_event, simulator)
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        stop_event.set()
        http_server.shutdown()
        http_server.server_close()
        http_thread.join(timeout=2)
        if reader is not None:
            reader.join(timeout=2)
        logger.info("采集代理已停止。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
