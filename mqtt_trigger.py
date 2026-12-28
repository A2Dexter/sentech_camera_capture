"""MQTT capture trigger: ack immediately, then success/fail on result topic."""

from __future__ import annotations

import json
import threading
from typing import Any, Optional

import paho.mqtt.client as mqtt

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("sentech_camera_capture.mqtt")

from .service import CaptureService


def _mqtt_client(client_id: str) -> mqtt.Client:
    if hasattr(mqtt, "CallbackAPIVersion"):
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, client_id=client_id)
    return mqtt.Client(client_id=client_id)


class MqttTrigger:
    def __init__(
        self,
        service: CaptureService,
        mqtt_cfg: dict[str, Any],
        *,
        accept_requests: bool = True,
        client_id: str = "sentech_camera_capture",
    ):
        self.service = service
        self.broker = str(mqtt_cfg.get("broker") or "127.0.0.1")
        self.port = int(mqtt_cfg.get("port") or 1883)
        self.trigger_topic = str(mqtt_cfg.get("trigger_topic") or "top_camera/capture/trigger")
        self.ack_topic = str(mqtt_cfg.get("ack_topic") or "top_camera/capture/ack")
        self.result_topic = str(mqtt_cfg.get("result_topic") or "top_camera/capture/result")
        self.accept_requests = accept_requests
        self.client = _mqtt_client(client_id)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self._connected = threading.Event()

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            logger.info(f"MQTT connected to {self.broker}:{self.port}")
            if self.accept_requests:
                client.subscribe(self.trigger_topic)
                logger.info(f"MQTT subscribed to {self.trigger_topic}")
            self._connected.set()
        else:
            logger.error(f"MQTT connect failed rc={rc}")

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception as exc:
            self.publish_result(
                {"cmd": "capture", "status": "fail", "error": f"invalid JSON: {exc}"}
            )
            return
        if not isinstance(payload, dict):
            self.publish_result(
                {"cmd": "capture", "status": "fail", "error": "payload must be a JSON object"}
            )
            return
        worker = threading.Thread(
            target=self.handle_payload, args=(payload,), daemon=True
        )
        worker.start()

    def publish_ack(self, payload: dict[str, Any]) -> None:
        self.client.publish(self.ack_topic, json.dumps(payload))

    def publish_result(self, payload: dict[str, Any]) -> None:
        self.client.publish(self.result_topic, json.dumps(payload))

    def reply(self, payload: dict[str, Any]) -> None:
        if payload.get("status") == "ack":
            self.publish_ack(payload)
        else:
            self.publish_result(payload)

    def handle_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.service.handle_request(payload, self.reply)

    def start(self) -> None:
        self.client.connect(self.broker, self.port, keepalive=30)
        self.client.loop_start()
        if not self._connected.wait(timeout=5):
            raise RuntimeError(f"MQTT broker {self.broker}:{self.port} did not connect")

    def stop(self) -> None:
        try:
            self.client.loop_stop()
        finally:
            try:
                self.client.disconnect()
            except Exception:
                pass


class MqttReplyOnly:
    """Publish DI ack/result on MQTT without accepting capture requests."""

    def __init__(self, mqtt_cfg: dict[str, Any], client_id: str = "sentech_camera_capture_di"):
        self._inner = MqttTrigger(
            service=None,  # type: ignore[arg-type]
            mqtt_cfg=mqtt_cfg,
            accept_requests=False,
            client_id=client_id,
        )

    def start(self) -> None:
        self._inner.start()

    def stop(self) -> None:
        self._inner.stop()

    def reply(self, payload: dict[str, Any]) -> None:
        self._inner.reply(payload)
