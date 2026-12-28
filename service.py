"""Shared capture-save-reply loop with a single-capture busy lock."""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("sentech_camera_capture.service")

from .config import di_settings, resolve_default_save_dir

ReplyFn = Callable[[dict[str, Any]], None]


def timestamp_filename(now: Optional[datetime] = None) -> str:
    stamp = now or datetime.now()
    millis = stamp.microsecond // 1000
    return f"top_camera_{stamp.strftime('%Y%m%d_%H%M%S')}_{millis:03d}.png"


def resolve_save_dir(
    request_save_dir: Any,
    cli_save_dir: Optional[str],
    config_save_dir: Path,
    request_has_save_dir: bool,
) -> Path:
    if request_has_save_dir:
        if request_save_dir is None or str(request_save_dir).strip() == "":
            raise ValueError("save_dir is empty")
        path = Path(str(request_save_dir).strip()).expanduser()
    elif cli_save_dir:
        path = Path(str(cli_save_dir).strip()).expanduser()
    else:
        path = Path(config_save_dir)

    if not path.is_absolute():
        path = Path.cwd() / path
    if path.exists() and not path.is_dir():
        raise ValueError(f"save_dir is not a directory: {path}")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"save_dir is unusable: {path} ({exc})") from exc
    if not path.is_dir():
        raise ValueError(f"save_dir is unusable: {path}")
    return path.resolve()


def save_image(image: np.ndarray, save_dir: Path, now: Optional[datetime] = None) -> Path:
    filename = timestamp_filename(now)
    dest = save_dir / filename
    ok = cv2.imwrite(str(dest), image)
    if not ok or not dest.is_file():
        raise RuntimeError(f"Failed to save image to {dest}")
    return dest.resolve()


class CaptureService:
    def __init__(
        self,
        camera: Any,
        cfg: dict[str, Any],
        cli_save_dir: Optional[str] = None,
        hardware_trigger: bool = False,
    ):
        self.camera = camera
        self.cfg = cfg
        self.cli_save_dir = cli_save_dir
        self.hardware_trigger = hardware_trigger
        self.config_save_dir = resolve_default_save_dir(cfg)
        self._lock = threading.Lock()

    def _ack(self, request_id: Any) -> dict[str, Any]:
        payload = {"cmd": "capture", "status": "ack"}
        if request_id is not None:
            payload["request_id"] = request_id
        return payload

    def _success(self, request_id: Any, path: Path) -> dict[str, Any]:
        payload = {"cmd": "capture", "status": "success", "path": str(path)}
        if request_id is not None:
            payload["request_id"] = request_id
        return payload

    def _fail(self, request_id: Any, error: str) -> dict[str, Any]:
        payload = {"cmd": "capture", "status": "fail", "error": error}
        if request_id is not None:
            payload["request_id"] = request_id
        return payload

    def handle_request(
        self,
        request: Optional[dict[str, Any]],
        reply: ReplyFn,
        *,
        allow_request_save_dir: bool = True,
        image: Optional[np.ndarray] = None,
    ) -> dict[str, Any]:
        request = request or {}
        request_id = request.get("request_id")
        cmd = request.get("cmd", "capture")
        if cmd not in (None, "capture"):
            result = self._fail(request_id, f"unsupported cmd: {cmd}")
            reply(result)
            return result

        if not self._lock.acquire(blocking=False):
            result = self._fail(request_id, "busy")
            reply(result)
            return result

        try:
            reply(self._ack(request_id))
            try:
                has_save_dir = allow_request_save_dir and ("save_dir" in request)
                save_dir = resolve_save_dir(
                    request.get("save_dir"),
                    self.cli_save_dir,
                    self.config_save_dir,
                    has_save_dir,
                )
                frame = image if image is not None else self._grab_frame()
                path = save_image(frame, save_dir)
                result = self._success(request_id, path)
            except Exception as exc:
                logger.exception(f"Capture failed: {exc}")
                result = self._fail(request_id, str(exc))
            reply(result)
            return result
        finally:
            self._lock.release()

    def _grab_frame(self) -> np.ndarray:
        if self.hardware_trigger:
            timeout_s = float(di_settings(self.cfg)["timeout_s"])
            return self.camera.wait_hardware_frame(timeout_s)
        return self.camera.capture()
