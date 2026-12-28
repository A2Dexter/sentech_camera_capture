"""CLI entry for the standalone top-camera capture service."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("sentech_camera_capture.main")

if __package__:
    from .camera import SentechCamera
    from .config import (
        DEFAULT_CONFIG_PATH,
        di_enabled,
        di_settings,
        load_config,
        mqtt_request_enabled,
        socket_request_enabled,
    )
    from .di_trigger import DiTrigger
    from .mqtt_trigger import MqttReplyOnly, MqttTrigger
    from .service import CaptureService
    from .socket_trigger import SocketTrigger
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from sentech_camera_capture.camera import SentechCamera
    from sentech_camera_capture.config import (
        DEFAULT_CONFIG_PATH,
        di_enabled,
        di_settings,
        load_config,
        mqtt_request_enabled,
        socket_request_enabled,
    )
    from sentech_camera_capture.di_trigger import DiTrigger
    from sentech_camera_capture.mqtt_trigger import MqttReplyOnly, MqttTrigger
    from sentech_camera_capture.service import CaptureService
    from sentech_camera_capture.socket_trigger import SocketTrigger


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Standalone top-camera capture service")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to config.yaml",
    )
    parser.add_argument(
        "--save-dir",
        default=None,
        help="Directory for saved capture images (overrides config save.dir)",
    )
    return parser.parse_args(argv)


def setup_logging(cfg: dict) -> None:
    log_dir = Path((cfg.get("log") or {}).get("dir") or "logs")
    if not log_dir.is_absolute():
        log_dir = Path(cfg.get("_config_dir") or Path(__file__).resolve().parent) / log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        logger.remove()
        logger.add(sys.stderr, level="INFO")
        logger.add(str(log_dir / "sentech_camera_capture.log"), rotation="10 MB", retention="7 days")
    except Exception:
        pass


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.config)
    setup_logging(cfg)

    camera_cfg = cfg.get("camera") or {}
    di_on = di_enabled(cfg)
    di = di_settings(cfg)
    camera = SentechCamera(
        serial=str(camera_cfg["serial"]),
        mac=str(camera_cfg["mac"]),
        camera_cfg=camera_cfg,
        trigger_source="hardware" if di_on else "software",
        di_line=di["line"],
        di_activation=di["activation"],
        capture_cfg=camera_cfg.get("capture") or {},
    )
    service = CaptureService(
        camera,
        cfg,
        cli_save_dir=args.save_dir,
        hardware_trigger=di_on,
    )

    mqtt_trigger = None
    socket_trigger = None
    di_trigger = None
    reply_mqtt = None
    reply_socket = None
    stop = False

    def _stop(*_args):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        if di_on:
            extra_replies = []
            if di["reply_mqtt"]:
                reply_mqtt = MqttReplyOnly(cfg.get("mqtt") or {})
                reply_mqtt.start()
                extra_replies.append(reply_mqtt.reply)
            if di["reply_socket"]:
                reply_socket = SocketTrigger(
                    service=None,
                    socket_cfg=cfg.get("socket") or {},
                    accept_requests=False,
                )
                reply_socket.start()
                extra_replies.append(reply_socket.broadcast)

            def combined_reply(payload):
                for fn in extra_replies:
                    fn(payload)

            di_trigger = DiTrigger(
                service,
                cfg,
                extra_reply=combined_reply if extra_replies else None,
            )
            di_trigger.start()
        else:
            if mqtt_request_enabled(cfg):
                mqtt_trigger = MqttTrigger(service, cfg.get("mqtt") or {})
                mqtt_trigger.start()
            if socket_request_enabled(cfg):
                socket_trigger = SocketTrigger(service, cfg.get("socket") or {})
                socket_trigger.start()

        logger.info("Top camera capture service running")
        while not stop:
            time.sleep(0.2)
    finally:
        if di_trigger is not None:
            di_trigger.stop()
        if mqtt_trigger is not None:
            mqtt_trigger.stop()
        if socket_trigger is not None:
            socket_trigger.stop()
        if reply_mqtt is not None:
            reply_mqtt.stop()
        if reply_socket is not None:
            reply_socket.stop()
        camera.close()
        logger.info("Top camera capture service stopped")
    return 0


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
