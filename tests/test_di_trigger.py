from pathlib import Path

from sentech_camera_capture.di_trigger import DiTrigger
from sentech_camera_capture.service import CaptureService
from sentech_camera_capture.tests.conftest import FakeCamera


def test_di_wait_save_log_reply(base_cfg, tmp_path, caplog):
    base_cfg["triggers"]["mqtt"] = False
    base_cfg["triggers"]["socket"] = False
    base_cfg["triggers"]["di"]["enabled"] = True
    camera = FakeCamera()
    service = CaptureService(camera, base_cfg, hardware_trigger=True)
    replies = []
    trigger = DiTrigger(service, base_cfg, extra_reply=replies.append)
    result = trigger.wait_once()
    assert camera.wait_calls == 1
    assert camera.capture_calls == 0
    assert result["status"] == "success"
    saved = Path(result["path"])
    assert saved.is_file()
    assert saved.name.startswith("top_camera_")
    assert [r["status"] for r in replies] == ["ack", "success"]


def test_di_uses_cli_save_dir(base_cfg, tmp_path):
    camera = FakeCamera()
    cli = tmp_path / "di_cli"
    service = CaptureService(
        camera, base_cfg, cli_save_dir=str(cli), hardware_trigger=True
    )
    trigger = DiTrigger(service, base_cfg)
    result = trigger.wait_once()
    assert result["status"] == "success"
    assert Path(result["path"]).parent == cli.resolve()
