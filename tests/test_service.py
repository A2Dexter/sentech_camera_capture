import threading
from pathlib import Path

from sentech_camera_capture.service import CaptureService, timestamp_filename
from sentech_camera_capture.tests.conftest import FakeCamera


def test_filename_contains_timestamp():
    name = timestamp_filename()
    assert name.startswith("top_camera_")
    assert name.endswith(".png")
    parts = name[len("top_camera_") : -4].split("_")
    assert len(parts) == 3
    assert len(parts[0]) == 8
    assert len(parts[1]) == 6
    assert len(parts[2]) == 3


def test_ack_then_success_saves_timestamped_file(service, tmp_path):
    replies = []
    result = service.handle_request(
        {"cmd": "capture", "request_id": "r1"},
        replies.append,
    )
    assert [r["status"] for r in replies] == ["ack", "success"]
    assert result["status"] == "success"
    saved = Path(result["path"])
    assert saved.is_file()
    assert saved.name.startswith("top_camera_")
    assert saved.parent == (tmp_path / "captures").resolve()


def test_request_save_dir_is_used_and_created(fake_camera, base_cfg, tmp_path):
    service = CaptureService(fake_camera, base_cfg, cli_save_dir=str(tmp_path / "cli"))
    target = tmp_path / "from_request"
    replies = []
    result = service.handle_request(
        {"cmd": "capture", "request_id": "r2", "save_dir": str(target)},
        replies.append,
    )
    assert result["status"] == "success"
    assert Path(result["path"]).parent == target.resolve()
    assert target.is_dir()


def test_cli_save_dir_used_when_request_omits_save_dir(fake_camera, base_cfg, tmp_path):
    cli = tmp_path / "cli_dir"
    service = CaptureService(fake_camera, base_cfg, cli_save_dir=str(cli))
    result = service.handle_request({"cmd": "capture"}, lambda _p: None)
    assert result["status"] == "success"
    assert Path(result["path"]).parent == cli.resolve()


def test_empty_save_dir_fails(service):
    replies = []
    result = service.handle_request(
        {"cmd": "capture", "request_id": "r3", "save_dir": "  "},
        replies.append,
    )
    assert replies[0]["status"] == "ack"
    assert result["status"] == "fail"
    assert "empty" in result["error"]


def test_save_failure_returns_fail(fake_camera, base_cfg, tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    service = CaptureService(fake_camera, base_cfg)
    result = service.handle_request(
        {"cmd": "capture", "save_dir": str(blocker)},
        lambda _p: None,
    )
    assert result["status"] == "fail"


def test_camera_failure_returns_fail_after_ack(base_cfg):
    service = CaptureService(FakeCamera(fail=True), base_cfg)
    replies = []
    result = service.handle_request({"cmd": "capture", "request_id": "r4"}, replies.append)
    assert [r["status"] for r in replies] == ["ack", "fail"]
    assert "camera boom" in result["error"]


def test_busy_path(base_cfg):
    camera = FakeCamera(delay=0.3)
    service = CaptureService(camera, base_cfg)
    first = {}
    started = threading.Event()

    def run_first():
        started.set()
        first["result"] = service.handle_request({"cmd": "capture", "request_id": "a"}, lambda _p: None)

    thread = threading.Thread(target=run_first)
    thread.start()
    started.wait(timeout=1)
    deadline = __import__("time").time() + 1
    while camera.capture_calls == 0 and __import__("time").time() < deadline:
        threading.Event().wait(0.01)
    replies = []
    second = service.handle_request({"cmd": "capture", "request_id": "b"}, replies.append)
    thread.join(timeout=2)
    assert first["result"]["status"] == "success"
    assert second["status"] == "fail"
    assert second["error"] == "busy"
    assert replies == [second]
