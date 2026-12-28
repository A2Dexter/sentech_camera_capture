from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sentech_camera_capture.config import load_config
from sentech_camera_capture.service import CaptureService


class FakeCamera:
    def __init__(self, image=None, fail=False, delay=0.0, hardware_image=None):
        self.image = image if image is not None else np.zeros((8, 8, 3), dtype=np.uint8)
        self.fail = fail
        self.delay = delay
        self.hardware_image = hardware_image if hardware_image is not None else self.image
        self.capture_calls = 0
        self.wait_calls = 0
        self.closed = False
        self._hw_ready = threading.Event()
        self._hw_ready.set()

    def capture(self):
        self.capture_calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("camera boom")
        return self.image.copy()

    def wait_hardware_frame(self, timeout_s):
        self.wait_calls += 1
        if not self._hw_ready.wait(timeout=timeout_s):
            raise TimeoutError("DI wait timeout")
        if self.fail:
            raise RuntimeError("di boom")
        return self.hardware_image.copy()

    def close(self):
        self.closed = True


@pytest.fixture
def module_dir(tmp_path):
    return tmp_path


@pytest.fixture
def base_cfg(tmp_path):
    cfg = {
        "camera": {"serial": "26GE182", "mac": "d4:7c:44:31:d9:f7"},
        "save": {"dir": str(tmp_path / "captures")},
        "mqtt": {
            "broker": "127.0.0.1",
            "port": 1883,
            "trigger_topic": "top_camera/capture/trigger",
            "ack_topic": "top_camera/capture/ack",
            "result_topic": "top_camera/capture/result",
        },
        "socket": {"host": "127.0.0.1", "port": 0},
        "triggers": {
            "mqtt": True,
            "socket": True,
            "di": {
                "enabled": False,
                "line": "Line0",
                "activation": "RisingEdge",
                "timeout_s": 0.2,
                "reply_mqtt": False,
                "reply_socket": False,
            },
        },
        "_config_dir": str(tmp_path),
        "_config_path": str(tmp_path / "config.yaml"),
    }
    return cfg


@pytest.fixture
def fake_camera():
    return FakeCamera()


@pytest.fixture
def service(fake_camera, base_cfg):
    return CaptureService(fake_camera, base_cfg)


def write_cfg(path: Path, data: dict) -> Path:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path
