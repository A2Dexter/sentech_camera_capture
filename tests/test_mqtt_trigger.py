from sentech_camera_capture.mqtt_trigger import MqttTrigger


def test_mqtt_ack_then_success(service, base_cfg, monkeypatch):
    published = []
    trigger = MqttTrigger(service, base_cfg["mqtt"])
    monkeypatch.setattr(trigger, "publish_ack", lambda payload: published.append(("ack", payload)))
    monkeypatch.setattr(
        trigger, "publish_result", lambda payload: published.append(("result", payload))
    )
    result = trigger.handle_payload({"cmd": "capture", "request_id": "m1"})
    assert result["status"] == "success"
    assert published[0][0] == "ack"
    assert published[0][1]["status"] == "ack"
    assert published[1][0] == "result"
    assert published[1][1]["status"] == "success"
    assert published[1][1]["path"]


def test_mqtt_ack_then_fail(base_cfg, monkeypatch):
    from sentech_camera_capture.service import CaptureService
    from sentech_camera_capture.tests.conftest import FakeCamera

    service = CaptureService(FakeCamera(fail=True), base_cfg)
    published = []
    trigger = MqttTrigger(service, base_cfg["mqtt"])
    monkeypatch.setattr(trigger, "publish_ack", lambda payload: published.append(payload))
    monkeypatch.setattr(trigger, "publish_result", lambda payload: published.append(payload))
    result = trigger.handle_payload({"cmd": "capture", "request_id": "m2"})
    assert [p["status"] for p in published] == ["ack", "fail"]
    assert result["status"] == "fail"
