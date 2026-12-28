"""TCP newline-delimited JSON capture trigger."""

from __future__ import annotations

import json
import socket
import threading
from typing import Any, Optional

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("sentech_camera_capture.socket")

from .service import CaptureService


def _parse_socket_request(text: str) -> dict[str, Any] | None:
    """Accept JSON objects, or Rainbow-safe lines: capture / capture,<request_id>."""
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except Exception:
            return None
        return payload if isinstance(payload, dict) else None
    if text == "capture":
        return {"cmd": "capture"}
    if text.startswith("capture,"):
        request_id = text.split(",", 1)[1].strip()
        payload: dict[str, Any] = {"cmd": "capture"}
        if request_id:
            payload["request_id"] = request_id
        return payload
    return None


class SocketTrigger:
    def __init__(
        self,
        service: Optional[CaptureService],
        socket_cfg: dict[str, Any],
        *,
        accept_requests: bool = True,
    ):
        self.service = service
        self.host = str(socket_cfg.get("host") or "0.0.0.0")
        self.port = int(socket_cfg.get("port") or 9100)
        self.accept_requests = accept_requests
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._clients: list[socket.socket] = []
        self._clients_lock = threading.Lock()
        self.bound_port: Optional[int] = None

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(8)
        sock.settimeout(0.5)
        self._sock = sock
        self.bound_port = sock.getsockname()[1]
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        logger.info(f"Socket trigger listening on {self.host}:{self.bound_port}")

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
        with self._clients_lock:
            clients = list(self._clients)
            self._clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                client, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            logger.info(f"Socket client connected from {addr}")
            with self._clients_lock:
                self._clients.append(client)
            threading.Thread(
                target=self._handle_client, args=(client,), daemon=True
            ).start()

    def _send(self, client: socket.socket, payload: dict[str, Any]) -> None:
        data = (json.dumps(payload) + "\n").encode("utf-8")
        client.sendall(data)

    def broadcast(self, payload: dict[str, Any]) -> None:
        with self._clients_lock:
            clients = list(self._clients)
        for client in clients:
            try:
                self._send(client, payload)
            except Exception as exc:
                logger.warning(f"Socket reply failed: {exc}")

    def handle_payload(self, payload: dict[str, Any], reply) -> dict[str, Any]:
        if self.service is None:
            raise RuntimeError("Socket request handling is disabled")
        return self.service.handle_request(payload, reply)

    def _handle_client(self, client: socket.socket) -> None:
        buf = b""
        try:
            client.settimeout(1.0)
            while not self._stop.is_set():
                try:
                    chunk = client.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    self._handle_line(client, line)
        except Exception as exc:
            logger.warning(f"Socket client error: {exc}")
        finally:
            with self._clients_lock:
                if client in self._clients:
                    self._clients.remove(client)
            try:
                client.close()
            except Exception:
                pass

    def _handle_line(self, client: socket.socket, line: bytes) -> None:
        def reply(payload: dict[str, Any]) -> None:
            self._send(client, payload)

        if not self.accept_requests:
            reply({"cmd": "capture", "status": "fail", "error": "socket requests disabled"})
            return
        text = line.decode("utf-8", errors="replace").strip()
        payload = _parse_socket_request(text)
        if payload is None:
            reply({"cmd": "capture", "status": "fail", "error": f"invalid request: {text}"})
            return
        self.handle_payload(payload, reply)
