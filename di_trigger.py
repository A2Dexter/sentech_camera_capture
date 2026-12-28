"""Hardware Line0 DI trigger loop. Default replies go to logs."""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("sentech_camera_capture.di")

from .config import di_settings
from .service import CaptureService

ReplyFn = Callable[[dict[str, Any]], None]


class DiTrigger:
    def __init__(
        self,
        service: CaptureService,
        cfg: dict[str, Any],
        extra_reply: Optional[ReplyFn] = None,
    ):
        self.service = service
        self.settings = di_settings(cfg)
        self.extra_reply = extra_reply
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _reply(self, payload: dict[str, Any]) -> None:
        status = payload.get("status")
        if status == "ack":
            logger.info(f"DI ack: {payload}")
        elif status == "success":
            logger.info(f"DI success: {payload}")
        else:
            logger.error(f"DI fail: {payload}")
        if self.extra_reply is not None:
            self.extra_reply(payload)

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info(
            f"DI trigger waiting on {self.settings['line']} "
            f"activation={self.settings['activation']}"
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.settings["timeout_s"] + 1)

    def wait_once(self) -> Optional[dict[str, Any]]:
        try:
            image = self.service.camera.wait_hardware_frame(self.settings["timeout_s"])
        except Exception as exc:
            logger.debug(f"DI wait timeout or error: {exc}")
            return None
        return self.service.handle_request(
            {"cmd": "capture"},
            self._reply,
            allow_request_save_dir=False,
            image=image,
        )

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.wait_once()
