# Top camera capture

Standalone Sentech capture service. It opens camera serial `26GE182`, checks MAC `d4:7c:44:31:d9:f7`, then saves one software-triggered (or Line0 DI) frame per request.

This package is independent of `vision_system_fw`. It does not run printer detection.

## Run

Use the conda Python that has `stapipy` (this PC: base `python3` 3.12):

```bash
cd /home/robot2/everint_refactor
python3 -m sentech_camera_capture.main --config sentech_camera_capture/config.yaml
python3 -m sentech_camera_capture.main --save-dir /tmp/top_camera_captures
```

Default config enables MQTT and socket request channels and leaves DI off.

## Trigger test menu

Keep the capture service running, then start the tester in another terminal:

```bash
cd /home/robot2/everint_refactor
python3 -m sentech_camera_capture.trigger_cli
python3 sentech_camera_capture/trigger_cli.py
```

The menu can send MQTT, socket, both, or loop N times without restarting. Broker, topics, and socket host/port come from `sentech_camera_capture/config.yaml`. Override them with flags such as `--mqtt-broker`, `--socket-port`, or `--config`.

Optional save location:

```bash
python3 -m sentech_camera_capture.trigger_cli --save-dir /tmp/top_camera_captures
```

Menu item `5` can also set `save_dir` for later triggers. One-shot flags:

```bash
python3 -m sentech_camera_capture.trigger_cli --mqtt
python3 -m sentech_camera_capture.trigger_cli --socket --loop 3
```

## Capture flow

1. Accept trigger
2. Reply `ack`
3. Capture one frame
4. Save `top_camera_YYYYMMDD_HHMMSS_mmm.png`
5. Reply `success` with the full path, or `fail` with an error

One capture runs at a time. A second request while busy gets `fail` / `busy`.

Save directory order: request `save_dir`, then CLI `--save-dir`, then config `save.dir`. Missing directories are created. An empty or unusable `save_dir` fails.

## MQTT

Broker default `127.0.0.1:1883`.

Trigger topic `top_camera/capture/trigger`:

```json
{"cmd":"capture","request_id":"r1","save_dir":"/optional/path"}
```

Ack topic `top_camera/capture/ack`, result topic `top_camera/capture/result`:

```json
{"cmd":"capture","request_id":"r1","status":"ack"}
{"cmd":"capture","request_id":"r1","status":"success","path":"/full/path/top_camera_....png"}
{"cmd":"capture","request_id":"r1","status":"fail","error":"busy"}
```

## Socket

TCP server default `0.0.0.0:9100`. Send one JSON object per line, or a Rainbow-safe line `capture` / `capture,<request_id>`. Replies come back on the same connection as newline-delimited JSON with the same fields as MQTT.

## DI

Set `triggers.di.enabled: true` and disable MQTT/socket request channels. DI is exclusive; mixed request channels fail at startup.

Camera uses `TriggerMode=On`, `TriggerSource=Line0` (configurable), `TriggerActivation=RisingEdge`. The service waits for the next Line0 frame and does not send `TriggerSoftware`.

Default DI replies are logs only. Optional `triggers.di.reply_mqtt` / `triggers.di.reply_socket` publish ack/result and do not accept capture requests.

Line0 / Hirose pin 2 is not wired on this bench. Cover DI with unit tests; skip live DI smoke until a pulse source exists.

## Tests

```bash
cd /home/robot2/everint_refactor
pytest sentech_camera_capture/tests
```

Unit tests use a fake camera and do not open GigE hardware.
