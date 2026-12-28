from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from sentech_camera_capture.trigger_cli import (
    build_capture_request,
    client_connect_host,
    parse_args,
    resolve_settings,
    run,
    send_mqtt_capture,
    send_socket_capture,
)


def test_build_request_uses_existing_contract():
    payload = build_capture_request("cli-1", save_dir="/tmp/caps")
    assert payload == {
        "cmd": "capture",
        "request_id": "cli-1",
        "save_dir": "/tmp/caps",
    }


def test_build_request_omits_blank_save_dir():
    assert build_capture_request("cli-2", save_dir="  ") == {
        "cmd": "capture",
        "request_id": "cli-2",
    }


def test_unspecified_socket_host_connects_locally():
    assert client_connect_host("0.0.0.0") == "127.0.0.1"
    assert client_connect_host("::") == "127.0.0.1"
    assert client_connect_host("192.168.10.20") == "192.168.10.20"


def test_settings_read_config_and_cli_overrides(tmp_path):
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        "camera:\n  serial: 26GE182\n  mac: d4:7c:44:31:d9:f7\n"
        "mqtt:\n  broker: 10.0.0.8\n  port: 1884\n"
        "  trigger_topic: t/trig\n  ack_topic: t/ack\n  result_topic: t/res\n"
        "socket:\n  host: 0.0.0.0\n  port: 9101\n"
        "triggers:\n  mqtt: true\n  socket: true\n  di:\n    enabled: false\n",
        encoding="utf-8",
    )
    args = parse_args(
        [
            "--config",
            str(cfg_path),
            "--mqtt-broker",
            "127.0.0.9",
            "--socket-port",
            "9200",
            "--save-dir",
            str(tmp_path / "out"),
        ]
    )
    settings = resolve_settings(args)
    assert settings["broker"] == "127.0.0.9"
    assert settings["mqtt_port"] == 1884
    assert settings["trigger_topic"] == "t/trig"
    assert settings["ack_topic"] == "t/ack"
    assert settings["result_topic"] == "t/res"
    assert settings["socket_host"] == "0.0.0.0"
    assert settings["socket_port"] == 9200
    assert settings["save_dir"] == str(tmp_path / "out")


def _start_json_echo_server(replies):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    received = {}

    def serve():
        conn, _addr = sock.accept()
        try:
            buf = b""
            while b"\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            received["payload"] = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
            for reply in replies:
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
        finally:
            conn.close()
            sock.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return port, received, thread


def test_socket_capture_prints_ack_and_result():
    replies = [
        {"cmd": "capture", "request_id": "s1", "status": "ack"},
        {
            "cmd": "capture",
            "request_id": "s1",
            "status": "success",
            "path": "/tmp/top_camera.png",
        },
    ]
    port, received, thread = _start_json_echo_server(replies)
    got = send_socket_capture(
        "0.0.0.0",
        port,
        {"cmd": "capture", "request_id": "s1"},
        timeout=2.0,
    )
    thread.join(timeout=2)
    assert received["payload"]["cmd"] == "capture"
    assert [item["status"] for item in got] == ["ack", "success"]
    assert got[1]["path"] == "/tmp/top_camera.png"


class FakeMqttClient:
    def __init__(self, client_id=""):
        self.client_id = client_id
        self.on_connect = None
        self.on_message = None
        self.on_subscribe = None
        self.published = []
        self.subscribed = []
        self._looping = False

    def connect(self, broker, port, keepalive=30):
        self.broker = broker
        self.port = port

    def loop_start(self):
        self._looping = True
        if self.on_connect:
            self.on_connect(self, None, {}, 0)

    def subscribe(self, topics):
        if isinstance(topics, str):
            self.subscribed.append(topics)
        else:
            for item in topics:
                self.subscribed.append(item[0] if isinstance(item, tuple) else item)
        if self.on_subscribe:
            self.on_subscribe(self, None, 1, [0, 0])

    def publish(self, topic, payload):
        self.published.append((topic, json.loads(payload)))
        request = json.loads(payload)
        rid = request.get("request_id")
        for msg_topic, body in (
            (
                "top_camera/capture/ack",
                {"cmd": "capture", "request_id": rid, "status": "ack"},
            ),
            (
                "top_camera/capture/result",
                {
                    "cmd": "capture",
                    "request_id": rid,
                    "status": "success",
                    "path": "/tmp/mqtt.png",
                },
            ),
        ):
            if self.on_message:
                msg = type("Msg", (), {})()
                msg.topic = msg_topic
                msg.payload = json.dumps(body).encode("utf-8")
                self.on_message(self, None, msg)

    def loop_stop(self):
        self._looping = False

    def disconnect(self):
        pass


def test_mqtt_capture_publishes_trigger_and_collects_replies():
    fake = FakeMqttClient()
    got = send_mqtt_capture(
        broker="127.0.0.1",
        port=1883,
        trigger_topic="top_camera/capture/trigger",
        ack_topic="top_camera/capture/ack",
        result_topic="top_camera/capture/result",
        payload={"cmd": "capture", "request_id": "m1"},
        timeout=2.0,
        client_factory=lambda: fake,
    )
    assert fake.published[0][0] == "top_camera/capture/trigger"
    assert fake.published[0][1]["cmd"] == "capture"
    assert "top_camera/capture/ack" in fake.subscribed
    assert "top_camera/capture/result" in fake.subscribed
    assert [item["status"] for item in got] == ["ack", "success"]
    assert got[1]["path"] == "/tmp/mqtt.png"


def test_noninteractive_mqtt_and_loop(capsys):
    mqtt_calls = []
    socket_calls = []

    def fake_mqtt(**kwargs):
        mqtt_calls.append(kwargs["payload"])
        rid = kwargs["payload"]["request_id"]
        return [
            {"cmd": "capture", "request_id": rid, "status": "ack"},
            {
                "cmd": "capture",
                "request_id": rid,
                "status": "success",
                "path": "/tmp/a.png",
            },
        ]

    def fake_socket(*_args, **_kwargs):
        socket_calls.append(1)
        return [{"status": "fail", "error": "should not run"}]

    rc = run(
        ["--mqtt", "--loop", "2", "--save-dir", "/tmp/cli_caps"],
        mqtt_sender=fake_mqtt,
        socket_sender=fake_socket,
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert len(mqtt_calls) == 2
    assert mqtt_calls[0]["save_dir"] == "/tmp/cli_caps"
    assert socket_calls == []
    assert "ack" in out
    assert "success" in out


def test_menu_socket_then_quit(capsys):
    replies = []

    def fake_socket(host, port, payload, timeout):
        replies.append(payload)
        return [
            {"cmd": "capture", "request_id": payload["request_id"], "status": "ack"},
            {
                "cmd": "capture",
                "request_id": payload["request_id"],
                "status": "success",
                "path": "/tmp/sock.png",
            },
        ]

    answers = iter(["2", "q"])
    rc = run(
        ["--save-dir", "/tmp/menu_caps"],
        input_fn=lambda _prompt="": next(answers),
        mqtt_sender=lambda **_k: (_ for _ in ()).throw(AssertionError("mqtt unused")),
        socket_sender=fake_socket,
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert replies[0]["save_dir"] == "/tmp/menu_caps"
    assert "ack" in out
    assert "/tmp/sock.png" in out


def test_menu_can_set_save_dir_then_mqtt(tmp_path):
    mqtt_payloads = []

    def fake_mqtt(**kwargs):
        mqtt_payloads.append(kwargs["payload"])
        return [
            {"status": "ack"},
            {"status": "success", "path": str(tmp_path / "x.png")},
        ]

    target = tmp_path / "picked"
    answers = iter(["5", str(target), "1", "q"])
    rc = run(
        [],
        input_fn=lambda _prompt="": next(answers),
        mqtt_sender=fake_mqtt,
        socket_sender=lambda *_a, **_k: [],
    )
    assert rc == 0
    assert mqtt_payloads[0]["save_dir"] == str(target)


def test_repo_default_config_path_resolves():
    args = parse_args([])
    settings = resolve_settings(args)
    assert Path(settings["config_path"]).name == "config.yaml"
    assert settings["broker"] == "127.0.0.1"
    assert settings["socket_port"] == 9100
    assert settings["trigger_topic"] == "top_camera/capture/trigger"
