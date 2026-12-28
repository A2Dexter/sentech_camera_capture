"""Load and validate sentech_camera_capture YAML config."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

import yaml

MODULE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = MODULE_DIR / "config.yaml"


class ConfigError(ValueError):
    """Raised when trigger flags or required fields are invalid."""


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, Mapping):
        return bool(value.get("enabled", default))
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _channel_enabled(triggers: Mapping[str, Any], name: str, default: bool) -> bool:
    if name not in triggers:
        return default
    return _as_bool(triggers.get(name), default)


def _di_section(triggers: Mapping[str, Any]) -> dict[str, Any]:
    raw = triggers.get("di", False)
    if isinstance(raw, Mapping):
        section = dict(raw)
        section["enabled"] = _as_bool(raw.get("enabled", False))
        return section
    return {"enabled": _as_bool(raw, False)}


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with config_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"Config {config_path} must be a mapping")
    cfg = deepcopy(data)
    cfg["_config_path"] = str(config_path.resolve())
    cfg["_config_dir"] = str(config_path.resolve().parent)
    validate_config(cfg)
    return cfg


def validate_config(cfg: Mapping[str, Any]) -> None:
    camera = cfg.get("camera") or {}
    serial = str(camera.get("serial") or "").strip()
    mac = str(camera.get("mac") or "").strip()
    if not serial:
        raise ConfigError("camera.serial is required")
    if not mac:
        raise ConfigError("camera.mac is required")

    triggers = cfg.get("triggers") or {}
    mqtt_on = _channel_enabled(triggers, "mqtt", True)
    socket_on = _channel_enabled(triggers, "socket", True)
    di = _di_section(triggers)
    di_on = bool(di.get("enabled"))

    if di_on and (mqtt_on or socket_on):
        raise ConfigError(
            "DI trigger is exclusive: disable triggers.mqtt and triggers.socket "
            "when triggers.di is enabled"
        )
    if not di_on and not mqtt_on and not socket_on:
        raise ConfigError("Enable at least one of triggers.mqtt, triggers.socket, or triggers.di")

    if di_on:
        reply_mqtt = _as_bool(di.get("reply_mqtt"), False)
        reply_socket = _as_bool(di.get("reply_socket"), False)
        if reply_socket and not (cfg.get("socket") or {}).get("port"):
            raise ConfigError("triggers.di.reply_socket requires socket.port")
        if reply_mqtt and not (cfg.get("mqtt") or {}).get("broker"):
            raise ConfigError("triggers.di.reply_mqtt requires mqtt.broker")


def mqtt_request_enabled(cfg: Mapping[str, Any]) -> bool:
    return _channel_enabled(cfg.get("triggers") or {}, "mqtt", True)


def socket_request_enabled(cfg: Mapping[str, Any]) -> bool:
    return _channel_enabled(cfg.get("triggers") or {}, "socket", True)


def di_enabled(cfg: Mapping[str, Any]) -> bool:
    return bool(_di_section(cfg.get("triggers") or {}).get("enabled"))


def di_settings(cfg: Mapping[str, Any]) -> dict[str, Any]:
    section = _di_section(cfg.get("triggers") or {})
    return {
        "enabled": bool(section.get("enabled")),
        "line": str(section.get("line") or "Line0"),
        "activation": str(section.get("activation") or "RisingEdge"),
        "timeout_s": float(section.get("timeout_s") or 10),
        "reply_mqtt": _as_bool(section.get("reply_mqtt"), False),
        "reply_socket": _as_bool(section.get("reply_socket"), False),
    }


def resolve_default_save_dir(cfg: Mapping[str, Any]) -> Path:
    raw = ((cfg.get("save") or {}).get("dir")) or "captures"
    path = Path(str(raw))
    if not path.is_absolute():
        path = Path(cfg.get("_config_dir") or MODULE_DIR) / path
    return path
