"""Interactive MQTT/socket capture trigger tester."""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

if __package__:
    from .config import DEFAULT_CONFIG_PATH, load_config
    from .mqtt_trigger import _mqtt_client
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from sentech_camera_capture.config import DEFAULT_CONFIG_PATH, load_config
    from sentech_camera_capture.mqtt_trigger import _mqtt_client

MqttSender = Callable[..., list[dict[str, Any]]]
SocketSender = Callable[..., list[dict[str, Any]]]
DEFAULT_TIMEOUT_S = 20.0
MENU = """
Top camera capture tester
save_dir: {save_dir}
1) MQTT capture trigger
2) Socket capture trigger
3) MQTT then socket
4) Loop N times
5) Set save_dir
q) Quit
""".strip()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send capture triggers to the standalone top-camera service"
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to config.yaml")
    parser.add_argument("--save-dir", default=None, help="Optional request save_dir")
    parser.add_argument("--mqtt-broker", default=None, help="Override mqtt.broker")
    parser.add_argument("--mqtt-port", type=int, default=None, help="Override mqtt.port")
    parser.add_argument("--mqtt-trigger-topic", default=None, help="Override mqtt.trigger_topic")
    parser.add_argument("--mqtt-ack-topic", default=None, help="Override mqtt.ack_topic")
    parser.add_argument("--mqtt-result-topic", default=None, help="Override mqtt.result_topic")
    parser.add_argument("--socket-host", default=None, help="Override socket.host")
    parser.add_argument("--socket-port", type=int, default=None, help="Override socket.port")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="Reply timeout seconds")
    parser.add_argument("--mqtt", action="store_true", help="Send one MQTT trigger and exit")
    parser.add_argument("--socket", action="store_true", help="Send one socket trigger and exit")
    parser.add_argument("--both", action="store_true", help="Send MQTT then socket and exit")
    parser.add_argument("--loop", type=int, default=1, help="Repeat non-interactive triggers N times")
    return parser.parse_args(argv)


def client_connect_host(host: str) -> str:
    text = str(host or "").strip()
    if text in {"", "0.0.0.0", "::", "[::]"}:
        return "127.0.0.1"
    return text


def build_capture_request(request_id: str, save_dir: Optional[str] = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"cmd": "capture", "request_id": request_id}
    if save_dir is not None and str(save_dir).strip():
        payload["save_dir"] = str(save_dir).strip()
    return payload


def resolve_settings(args: argparse.Namespace) -> dict[str, Any]:
    cfg = load_config(args.config)
    mqtt_cfg = cfg.get("mqtt") or {}
    socket_cfg = cfg.get("socket") or {}
    save_dir = args.save_dir
    return {
        "config_path": str(Path(args.config).resolve()),
        "broker": args.mqtt_broker or str(mqtt_cfg.get("broker") or "127.0.0.1"),
        "mqtt_port": int(args.mqtt_port if args.mqtt_port is not None else mqtt_cfg.get("port") or 1883),
        "trigger_topic": args.mqtt_trigger_topic
        or str(mqtt_cfg.get("trigger_topic") or "top_camera/capture/trigger"),
        "ack_topic": args.mqtt_ack_topic or str(mqtt_cfg.get("ack_topic") or "top_camera/capture/ack"),
        "result_topic": args.mqtt_result_topic
        or str(mqtt_cfg.get("result_topic") or "top_camera/capture/result"),
        "socket_host": args.socket_host or str(socket_cfg.get("host") or "0.0.0.0"),
        "socket_port": int(
            args.socket_port if args.socket_port is not None else socket_cfg.get("port") or 9100
        ),
        "save_dir": save_dir.strip() if isinstance(save_dir, str) and save_dir.strip() else None,
        "timeout": float(args.timeout),
    }


def _decode_json(raw: bytes | str) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _is_terminal(payload: dict[str, Any]) -> bool:
    return str(payload.get("status") or "") in {"success", "fail"}


def _matches_request(payload: dict[str, Any], request_id: Any) -> bool:
    if request_id is None or "request_id" not in payload:
        return True
    return payload.get("request_id") == request_id


def send_socket_capture(
    host: str,
    port: int,
    payload: dict[str, Any],
    timeout: float = DEFAULT_TIMEOUT_S,
) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    deadline = time.time() + float(timeout)
    conn = socket.create_connection((client_connect_host(host), int(port)), timeout=timeout)
    try:
        conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = b""
        while time.time() < deadline:
            remaining = max(0.05, deadline - time.time())
            conn.settimeout(remaining)
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                item = _decode_json(line)
                if item is None or not _matches_request(item, payload.get("request_id")):
                    continue
                replies.append(item)
                if _is_terminal(item):
                    return replies
        if not replies:
            raise TimeoutError(f"socket {host}:{port} returned no capture reply")
        if not _is_terminal(replies[-1]):
            raise TimeoutError(f"socket {host}:{port} timed out waiting for result: {replies}")
        return replies
    finally:
        conn.close()


def send_mqtt_capture(
    *,
    broker: str,
    port: int,
    trigger_topic: str,
    ack_topic: str,
    result_topic: str,
    payload: dict[str, Any],
    timeout: float = DEFAULT_TIMEOUT_S,
    client_factory: Optional[Callable[[], Any]] = None,
) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    connected = threading.Event()
    subscribed = threading.Event()
    done = threading.Event()
    request_id = payload.get("request_id")
    factory = client_factory or (lambda: _mqtt_client("sentech_camera_capture_cli"))
    client = factory()

    def on_connect(mqtt_client, _userdata, _flags, rc):
        if rc == 0:
            mqtt_client.subscribe([(ack_topic, 0), (result_topic, 0)])
            connected.set()
        else:
            connected.set()

    def on_subscribe(_mqtt_client, _userdata, _mid, _granted):
        subscribed.set()

    def on_message(_mqtt_client, _userdata, msg):
        item = _decode_json(msg.payload)
        if item is None or not _matches_request(item, request_id):
            return
        replies.append(item)
        if _is_terminal(item):
            done.set()

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    client.connect(broker, int(port), keepalive=30)
    client.loop_start()
    try:
        if not connected.wait(timeout):
            raise TimeoutError(f"MQTT broker {broker}:{port} did not connect")
        if not subscribed.wait(min(2.0, timeout)):
            # Some brokers/clients skip SUBACK callbacks; publish anyway after connect.
            pass
        client.publish(trigger_topic, json.dumps(payload))
        if not done.wait(timeout):
            raise TimeoutError(f"MQTT timed out waiting for result: {replies}")
        return replies
    finally:
        try:
            client.loop_stop()
        finally:
            try:
                client.disconnect()
            except Exception:
                pass


def _print_replies(channel: str, replies: list[dict[str, Any]], print_fn=print) -> None:
    for item in replies:
        status = item.get("status") or "reply"
        print_fn(f"{channel} {status}: {json.dumps(item, ensure_ascii=True)}")


def _next_request_id(counter: list[int]) -> str:
    counter[0] += 1
    return f"cli-{counter[0]}"


def send_channel(
    channel: str,
    settings: dict[str, Any],
    request_id: str,
    mqtt_sender: MqttSender,
    socket_sender: SocketSender,
    print_fn=print,
) -> bool:
    payload = build_capture_request(request_id, settings.get("save_dir"))
    try:
        if channel == "mqtt":
            replies = mqtt_sender(
                broker=settings["broker"],
                port=settings["mqtt_port"],
                trigger_topic=settings["trigger_topic"],
                ack_topic=settings["ack_topic"],
                result_topic=settings["result_topic"],
                payload=payload,
                timeout=settings["timeout"],
            )
        else:
            replies = socket_sender(
                settings["socket_host"],
                settings["socket_port"],
                payload,
                settings["timeout"],
            )
    except Exception as exc:
        print_fn(f"{channel} error: {exc}")
        return False
    _print_replies(channel, replies, print_fn=print_fn)
    return bool(replies) and replies[-1].get("status") == "success"


def send_channels(
    channels: list[str],
    settings: dict[str, Any],
    loops: int,
    mqtt_sender: MqttSender,
    socket_sender: SocketSender,
    print_fn=print,
) -> bool:
    counter = [0]
    ok = True
    for _ in range(max(1, int(loops))):
        for channel in channels:
            if not send_channel(
                channel,
                settings,
                _next_request_id(counter),
                mqtt_sender,
                socket_sender,
                print_fn=print_fn,
            ):
                ok = False
    return ok


def _prompt(input_fn, text: str) -> str:
    try:
        return str(input_fn(text)).strip()
    except EOFError:
        return "q"


def run_menu(
    settings: dict[str, Any],
    *,
    input_fn=input,
    print_fn=print,
    mqtt_sender: MqttSender = send_mqtt_capture,
    socket_sender: SocketSender = send_socket_capture,
) -> int:
    counter = [0]
    while True:
        save_label = settings.get("save_dir") or "(service default)"
        print_fn(MENU.format(save_dir=save_label))
        choice = _prompt(input_fn, "> ").lower()
        if choice in {"q", "quit", "exit"}:
            return 0
        if choice == "5":
            raw = _prompt(input_fn, "save_dir (blank = service default): ")
            settings["save_dir"] = raw or None
            continue
        if choice == "1":
            send_channel("mqtt", settings, _next_request_id(counter), mqtt_sender, socket_sender, print_fn)
            continue
        if choice == "2":
            send_channel("socket", settings, _next_request_id(counter), mqtt_sender, socket_sender, print_fn)
            continue
        if choice == "3":
            send_channels(["mqtt", "socket"], settings, 1, mqtt_sender, socket_sender, print_fn)
            continue
        if choice == "4":
            channel_raw = _prompt(input_fn, "channel (mqtt/socket/both): ").lower() or "mqtt"
            count_raw = _prompt(input_fn, "N: ") or "1"
            try:
                count = max(1, int(count_raw))
            except ValueError:
                print_fn("N must be an integer")
                continue
            if channel_raw == "both":
                channels = ["mqtt", "socket"]
            elif channel_raw in {"mqtt", "socket"}:
                channels = [channel_raw]
            else:
                print_fn("channel must be mqtt, socket, or both")
                continue
            send_channels(channels, settings, count, mqtt_sender, socket_sender, print_fn)
            continue
        print_fn("unknown choice")


def run(
    argv: list[str] | None = None,
    *,
    input_fn=input,
    print_fn=print,
    mqtt_sender: MqttSender = send_mqtt_capture,
    socket_sender: SocketSender = send_socket_capture,
) -> int:
    args = parse_args(argv)
    settings = resolve_settings(args)
    if args.loop < 1:
        print_fn("--loop must be >= 1")
        return 2
    channels: list[str] = []
    if args.both or (args.mqtt and args.socket):
        channels = ["mqtt", "socket"]
    elif args.mqtt:
        channels = ["mqtt"]
    elif args.socket:
        channels = ["socket"]
    if channels:
        ok = send_channels(
            channels,
            settings,
            args.loop,
            mqtt_sender,
            socket_sender,
            print_fn=print_fn,
        )
        return 0 if ok else 1
    return run_menu(
        settings,
        input_fn=input_fn,
        print_fn=print_fn,
        mqtt_sender=mqtt_sender,
        socket_sender=socket_sender,
    )


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
