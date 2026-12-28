import json
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request

import pcb_agent


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class SensorParsingTests(unittest.TestCase):
    def test_parse_json_metrics(self):
        metrics = pcb_agent.parse_sensor_line(
            '{"temperature": 36.5, "humidity": 55, "ok": true, "note": "normal"}'
        )
        self.assertEqual(
            metrics,
            {"temperature": 36.5, "humidity": 55, "ok": True, "note": "normal"},
        )

    def test_parse_wrapped_metrics(self):
        metrics = pcb_agent.parse_sensor_line(
            '{"metrics": {"voltage": 3.31, "current": 0.86}}'
        )
        self.assertEqual(metrics, {"voltage": 3.31, "current": 0.86})

    def test_parse_key_value_text(self):
        metrics = pcb_agent.parse_sensor_line(
            "temperature=36.5, humidity=55; voltage=3.31 state=normal"
        )
        self.assertEqual(
            metrics,
            {
                "temperature": 36.5,
                "humidity": 55,
                "voltage": 3.31,
                "state": "normal",
            },
        )

    def test_non_scalar_json_values_are_ignored(self):
        metrics = pcb_agent.parse_sensor_line(
            '{"temperature": 36.5, "nested": {"a": 1}, "values": [1, 2]}'
        )
        self.assertEqual(metrics, {"temperature": 36.5})

    def test_invalid_lines_return_none(self):
        for line in ("", "   ", "not a reading", "[1, 2, 3]", '{"nested": {"a": 1}}'):
            with self.subTest(line=line):
                self.assertIsNone(pcb_agent.parse_sensor_line(line))


class SimulatorTests(unittest.TestCase):
    def test_sample_contains_finite_expected_metrics(self):
        sensor = pcb_agent.SimulatedSensor(seed=42)
        sample = sensor.sample()
        for key in ("temperature", "humidity", "pressure", "voltage", "current"):
            self.assertIn(key, sample)
            self.assertIsInstance(sample[key], (int, float))


class SensorStateTests(unittest.TestCase):
    def test_update_and_snapshot(self):
        state = pcb_agent.SensorState()
        self.assertIsNone(state.snapshot()["latest_metrics"])
        self.assertFalse(state.snapshot()["sensor_connected"])

        state.update_reading({"temperature": 36.5}, "2026-12-28T10:00:00+08:00")
        snapshot = state.snapshot()
        self.assertEqual(snapshot["latest_metrics"], {"temperature": 36.5})
        self.assertEqual(snapshot["frame_at"], "2026-12-28T10:00:00+08:00")
        self.assertEqual(snapshot["frame_seq"], 1)
        self.assertTrue(snapshot["sensor_connected"])


class LocalApiTests(unittest.TestCase):
    def setUp(self):
        self.config = pcb_agent.AgentConfig(
            device_id="TEST-LINUX-01",
            device_name="测试节点",
            backend_url="http://127.0.0.1:8000",
            ingest_token="test-token",
            sensor_mode="tcp",
        )
        self.state = pcb_agent.SensorState()
        self.runtime = pcb_agent.RuntimeStatus()
        self.server = pcb_agent.AgentHTTPServer(
            ("127.0.0.1", 0),
            pcb_agent.AgentRequestHandler,
            self.config,
            self.state,
            self.runtime,
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get_json(self, path):
        with urllib.request.urlopen(self.base_url + path, timeout=2) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_health_and_status(self):
        status, payload = self.get_json("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["device_id"], "TEST-LINUX-01")

        status, payload = self.get_json("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(payload["device_id"], "TEST-LINUX-01")
        self.assertEqual(payload["ingest_url"], self.config.ingest_url)
        self.assertEqual(payload["sensor_mode"], "tcp")
        # 测试里没有启动 TCP 读取线程，因此传感器尚未连接。
        self.assertFalse(payload["sensor_connected"])

    def test_latest_returns_503_until_first_reading(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get_json("/api/latest")
        self.assertEqual(ctx.exception.code, 503)

        self.state.update_reading(
            {"temperature": 36.5, "voltage": 3.3},
            "2026-12-28T10:00:00+08:00",
        )
        status, payload = self.get_json("/api/latest")
        self.assertEqual(status, 200)
        self.assertEqual(payload["device_id"], "TEST-LINUX-01")
        self.assertEqual(payload["recorded_at"], "2026-12-28T10:00:00+08:00")
        self.assertEqual(payload["metrics"], {"temperature": 36.5, "voltage": 3.3})

    def test_unknown_path_returns_404(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get_json("/api/unknown")
        self.assertEqual(ctx.exception.code, 404)


class PayloadTests(unittest.TestCase):
    def test_heartbeat_payload_has_no_metrics(self):
        config = pcb_agent.AgentConfig(
            device_id="PCB-LINUX-01",
            device_name="一号机",
            location="A 车间",
            backend_url="http://192.168.1.10:8000/",
            ingest_token="token",
        )
        payload = pcb_agent.build_ingest_payload(
            config,
            include_metrics=False,
            metrics={"temperature": 36.5},
            recorded_at="2026-12-28T10:00:00+08:00",
        )
        self.assertEqual(payload["device_id"], "PCB-LINUX-01")
        self.assertEqual(payload["device_name"], "一号机")
        self.assertEqual(payload["location"], "A 车间")
        self.assertNotIn("metrics", payload)
        self.assertEqual(config.ingest_url, "http://192.168.1.10:8000/api/v1/telemetry/ingest/")

    def test_metrics_payload_uses_recorded_at(self):
        config = pcb_agent.AgentConfig(
            device_id="PCB-LINUX-01",
            backend_url="http://127.0.0.1:8000",
            ingest_token="token",
        )
        payload = pcb_agent.build_ingest_payload(
            config,
            include_metrics=True,
            metrics={"temperature": 36.5},
            recorded_at="2026-12-28T10:00:00+08:00",
        )
        self.assertEqual(payload["metrics"], {"temperature": 36.5})
        self.assertEqual(payload["timestamp"], "2026-12-28T10:00:00+08:00")


class TcpSensorReaderTests(unittest.TestCase):
    def test_reads_json_and_key_value_lines(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(3)
        port = server.getsockname()[1]

        config = pcb_agent.AgentConfig(
            device_id="TEST-TCP-01",
            backend_url="http://127.0.0.1:8000",
            ingest_token="token",
            sensor_mode="tcp",
            sensor_host="127.0.0.1",
            sensor_port=port,
        )
        state = pcb_agent.SensorState()
        stop_event = threading.Event()
        reader = pcb_agent.TcpSensorReader(config, state, stop_event)
        reader.start()

        connection = None
        try:
            connection, _ = server.accept()
            connection.sendall(b'{"temperature": 36.5, "humidity": 55}\n')
            connection.sendall(b"voltage=3.31,current=0.86\n")
            connected = wait_until(lambda: state.snapshot()["frame_seq"] >= 2)
            snapshot = state.snapshot()
            self.assertTrue(connected, "TCP 读取线程没有收到两帧数据")
            self.assertTrue(snapshot["sensor_connected"])
            self.assertEqual(
                snapshot["latest_metrics"], {"voltage": 3.31, "current": 0.86}
            )
            self.assertEqual(snapshot["frames_received"], 2)

            # 无效数据行只累计 invalid_frames，不影响已经收到的数据。
            connection.sendall(b"not-a-valid-reading\n")
            invalid = wait_until(lambda: state.snapshot()["invalid_frames"] == 1)
            self.assertTrue(invalid)
            self.assertEqual(
                state.snapshot()["latest_metrics"], {"voltage": 3.31, "current": 0.86}
            )
        finally:
            stop_event.set()
            if connection is not None:
                connection.close()
            reader.join(timeout=2)
            server.close()
            self.assertFalse(reader.is_alive())


class UdpSensorReaderTests(unittest.TestCase):
    def test_receives_udp_datagram(self):
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()

        config = pcb_agent.AgentConfig(
            device_id="TEST-UDP-01",
            backend_url="http://127.0.0.1:8000",
            ingest_token="token",
            sensor_mode="udp",
            sensor_host="127.0.0.1",
            sensor_port=port,
            sensor_timeout=0.5,
            reconnect_interval=0.1,
        )
        state = pcb_agent.SensorState()
        stop_event = threading.Event()
        reader = pcb_agent.UdpSensorReader(config, state, stop_event)
        reader.start()

        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.assertTrue(
                wait_until(lambda: state.snapshot()["sensor_connected"]),
                "UDP 监听线程没有启动",
            )
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and state.snapshot()["frame_seq"] == 0:
                sender.sendto(b"temperature=37.2,humidity=48", ("127.0.0.1", port))
                time.sleep(0.05)

            snapshot = state.snapshot()
            self.assertEqual(snapshot["latest_metrics"], {"temperature": 37.2, "humidity": 48})
            self.assertTrue(snapshot["sensor_connected"])
            self.assertEqual(snapshot["invalid_frames"], 0)

            # 超过 sensor_timeout 没有数据包后应标记为未连接。
            disconnected = wait_until(
                lambda: not state.snapshot()["sensor_connected"], timeout=2.0
            )
            self.assertTrue(disconnected)
        finally:
            stop_event.set()
            sender.close()
            reader.join(timeout=2)
            self.assertFalse(reader.is_alive())


if __name__ == "__main__":
    unittest.main()
