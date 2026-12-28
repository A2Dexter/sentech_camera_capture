import json
import socket
import time

from sentech_camera_capture.socket_trigger import SocketTrigger


def _recv_json(conn, timeout=2.0):
    conn.settimeout(timeout)
    buf = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        chunk = conn.recv(4096)
        if not chunk:
            break
        buf += chunk
        if b"\n" in buf:
            line, _rest = buf.split(b"\n", 1)
            return json.loads(line.decode("utf-8"))
    raise TimeoutError(f"no JSON line, got {buf!r}")


def test_socket_ack_then_success(service, base_cfg):
    trigger = SocketTrigger(service, {"host": "127.0.0.1", "port": 0})
    trigger.start()
    try:
        conn = socket.create_connection(("127.0.0.1", trigger.bound_port), timeout=2)
        conn.sendall(b'{"cmd":"capture","request_id":"s1"}\n')
        ack = _recv_json(conn)
        result = _recv_json(conn)
        conn.close()
    finally:
        trigger.stop()
    assert ack["status"] == "ack"
    assert result["status"] == "success"
    assert result["path"]


def test_socket_plain_capture_command(service, base_cfg):
    trigger = SocketTrigger(service, {"host": "127.0.0.1", "port": 19100})
    trigger.start()
    try:
        conn = socket.create_connection(("127.0.0.1", trigger.bound_port), timeout=2)
        conn.sendall(b"capture,c1\n")
        ack = _recv_json(conn)
        result = _recv_json(conn)
        conn.close()
    finally:
        trigger.stop()
    assert ack["status"] == "ack"
    assert ack["request_id"] == "c1"
    assert result["status"] == "success"
    assert result["path"]


def test_socket_ack_then_fail(base_cfg):
    from sentech_camera_capture.service import CaptureService
    from sentech_camera_capture.tests.conftest import FakeCamera

    service = CaptureService(FakeCamera(fail=True), base_cfg)
    trigger = SocketTrigger(service, {"host": "127.0.0.1", "port": 0})
    trigger.start()
    try:
        conn = socket.create_connection(("127.0.0.1", trigger.bound_port), timeout=2)
        conn.sendall(b'{"cmd":"capture","request_id":"s2"}\n')
        ack = _recv_json(conn)
        result = _recv_json(conn)
        conn.close()
    finally:
        trigger.stop()
    assert ack["status"] == "ack"
    assert result["status"] == "fail"
