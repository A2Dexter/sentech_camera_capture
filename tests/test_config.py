from pathlib import Path

import pytest

from sentech_camera_capture.config import ConfigError, load_config, validate_config
from sentech_camera_capture.tests.conftest import write_cfg


def _minimal(**trigger_overrides):
    triggers = {"mqtt": True, "socket": True, "di": {"enabled": False}}
    triggers.update(trigger_overrides)
    return {
        "camera": {"serial": "26GE182", "mac": "d4:7c:44:31:d9:f7"},
        "save": {"dir": "captures"},
        "mqtt": {"broker": "127.0.0.1"},
        "socket": {"port": 9100},
        "triggers": triggers,
    }


def test_default_runtime_enables_mqtt_and_socket_not_di(tmp_path):
    path = write_cfg(tmp_path / "config.yaml", _minimal())
    cfg = load_config(path)
    assert cfg["triggers"]["mqtt"] is True
    assert cfg["triggers"]["socket"] is True
    assert cfg["triggers"]["di"]["enabled"] is False


def test_mqtt_and_socket_may_be_enabled_together():
    validate_config(_minimal(mqtt=True, socket=True, di={"enabled": False}))


def test_di_exclusive_of_mqtt_request_channel():
    with pytest.raises(ConfigError, match="exclusive"):
        validate_config(_minimal(mqtt=True, socket=False, di={"enabled": True}))


def test_di_exclusive_of_socket_request_channel():
    with pytest.raises(ConfigError, match="exclusive"):
        validate_config(_minimal(mqtt=False, socket=True, di={"enabled": True}))


def test_di_alone_is_valid():
    validate_config(_minimal(mqtt=False, socket=False, di={"enabled": True}))


def test_di_reply_only_transports_allowed_with_di():
    validate_config(
        _minimal(
            mqtt=False,
            socket=False,
            di={"enabled": True, "reply_mqtt": True, "reply_socket": True},
        )
    )


def test_repo_default_config_loads():
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.yaml")
    assert cfg["camera"]["serial"] == "26GE182"
    assert cfg["triggers"]["mqtt"] is True
    assert cfg["triggers"]["di"]["enabled"] is False
