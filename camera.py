"""Sentech / StApi capture for the standalone top-camera module."""

from __future__ import annotations

import time
from typing import Any, Optional

import numpy as np

try:
    from loguru import logger
except ImportError:  # pragma: no cover - stdlib fallback
    import logging

    logger = logging.getLogger("sentech_camera_capture.camera")


def normalize_serial(serial: Any) -> str:
    return str(serial).strip().upper()


def normalize_mac(value: Any) -> str:
    if value is None:
        raise ValueError("MAC address is missing")
    if isinstance(value, int):
        hexstr = f"{value:012x}"
        return ":".join(hexstr[i : i + 2] for i in range(0, 12, 2))
    text = str(value).strip().lower().replace("-", ":").replace(".", "")
    if ":" not in text and len(text) == 12 and all(c in "0123456789abcdef" for c in text):
        text = ":".join(text[i : i + 2] for i in range(0, 12, 2))
    parts = text.split(":")
    if len(parts) != 6 or any(len(p) != 2 for p in parts):
        # Integer encoded as decimal string
        if str(value).strip().isdigit():
            return normalize_mac(int(str(value).strip()))
        raise ValueError(f"Unusable MAC address: {value!r}")
    return ":".join(p.zfill(2) for p in parts)


def macs_equal(left: Any, right: Any) -> bool:
    return normalize_mac(left) == normalize_mac(right)


def verify_identity(actual_serial: Any, actual_mac: Any, expected_serial: Any, expected_mac: Any) -> None:
    if normalize_serial(actual_serial) != normalize_serial(expected_serial):
        raise RuntimeError(
            f"Camera serial mismatch: opened {actual_serial!r}, expected {expected_serial!r}"
        )
    if not macs_equal(actual_mac, expected_mac):
        raise RuntimeError(
            f"Camera MAC mismatch: opened {normalize_mac(actual_mac)}, "
            f"expected {normalize_mac(expected_mac)}"
        )


def connect_by_serial(system: Any, required_serial: Any) -> Any:
    wanted = normalize_serial(required_serial)
    available: list[str] = []
    for iface_idx in range(system.interface_count):
        iface = system.get_interface(iface_idx)
        try:
            iface.update_device_list()
        except Exception:
            pass
        for dev_idx in range(iface.device_count):
            info = iface.get_device_info(dev_idx)
            serial = normalize_serial(info.serial_number)
            available.append(serial)
            if serial != wanted:
                continue
            device = iface.create_device_by_index(dev_idx)
            logger.info(
                f"Connected to camera (serial match): {info.display_name} "
                f"(serial {info.serial_number})"
            )
            return device
    raise RuntimeError(
        f"GigE camera serial {required_serial!r} not found. Available: {available or 'none'}"
    )


def read_device_mac(device: Any) -> Any:
    nodemap = device.remote_port.nodemap
    node = nodemap.get_node("GevMACAddress")
    if node is None:
        raise RuntimeError("Camera GevMACAddress node is missing")
    if hasattr(node, "value"):
        return node.value
    if hasattr(node, "get"):
        return node.get()
    raise RuntimeError("Camera GevMACAddress node is not readable")


def _safe_call(label: str, fn: Any) -> None:
    if fn is None or not callable(fn):
        return
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 — hardware teardown must not raise
        logger.warning(f"Sentech release {label} failed: {exc}")


def release_sentech_handles(camera: Any) -> None:
    device = getattr(camera, "st_device", None)
    datastream = getattr(camera, "st_datastream", None)

    for attr in ("st_converter", "trigger_software"):
        if hasattr(camera, attr):
            setattr(camera, attr, None)

    _safe_call("acquisition_stop", getattr(device, "acquisition_stop", None))
    _safe_call("stop_acquisition", getattr(datastream, "stop_acquisition", None))
    _safe_call("datastream.close", getattr(datastream, "close", None))

    if hasattr(camera, "st_datastream"):
        camera.st_datastream = None
    datastream = None

    _safe_call("device.disconnect", getattr(device, "disconnect", None))
    if device is not None and not hasattr(device, "disconnect"):
        _safe_call("device.release", getattr(device, "release", None))

    for attr in ("st_device", "st_system", "st_nodemap"):
        if hasattr(camera, attr):
            setattr(camera, attr, None)

    logger.info("Camera acquisition stopped and handles released.")


class SentechCamera:
    """Open one Sentech GigE camera by serial, verify MAC, capture frames."""

    def __init__(
        self,
        serial: str,
        mac: str,
        camera_cfg: Optional[dict] = None,
        trigger_source: str = "software",
        di_line: str = "Line0",
        di_activation: str = "RisingEdge",
        capture_cfg: Optional[dict] = None,
    ):
        import stapipy as st

        self._st = st
        self.serial = serial
        self.mac = mac
        self.trigger_source = trigger_source
        self.hardware_trigger = trigger_source != "software"
        capture_cfg = capture_cfg or {}
        self.flush_timeout_ms = int(capture_cfg.get("flush_timeout_ms", 50))
        self.read_timeout_ms = int(capture_cfg.get("read_timeout_ms", 2000))
        self.max_retries = int(capture_cfg.get("max_retries", 7))

        logger.info("Initializing StApi...")
        st.initialize()
        logger.info(f"Searching for GigE camera serial {serial}...")
        self.st_system = st.create_system()
        self.st_device = connect_by_serial(self.st_system, serial)

        opened_serial = getattr(self.st_device.info, "serial_number", serial)
        opened_mac = read_device_mac(self.st_device)
        try:
            verify_identity(opened_serial, opened_mac, serial, mac)
        except Exception:
            release_sentech_handles(self)
            raise
        logger.info(
            f"Verified camera serial {normalize_serial(opened_serial)} "
            f"MAC {normalize_mac(opened_mac)}"
        )

        if camera_cfg:
            self._apply_camera_settings(camera_cfg)

        nodemap = self.st_device.remote_port.nodemap
        self._configure_trigger(nodemap, di_line, di_activation)

        self.st_datastream = self.st_device.create_datastream()
        self.st_converter = st.create_converter(st.EStConverterType.PixelFormat)
        self.st_converter.destination_pixel_format = (
            st.EStPixelFormatNamingConvention.BGR8
        )
        self.st_datastream.start_acquisition()
        self.st_device.acquisition_start()

    def set_enumeration(self, nodemap, enum_name, entry_name):
        st = self._st
        enum_node = st.PyIEnumeration(nodemap.get_node(enum_name))
        entry_node = st.PyIEnumEntry(enum_node[entry_name])
        enum_node.set_entry_value(entry_node)

    def _configure_trigger(self, nodemap, di_line: str, di_activation: str) -> None:
        st = self._st
        try:
            self.set_enumeration(nodemap, "TriggerSelector", "FrameStart")
        except st.PyStError:
            self.set_enumeration(nodemap, "TriggerSelector", "ExposureStart")

        self.set_enumeration(nodemap, "TriggerMode", "On")
        if self.hardware_trigger:
            self.set_enumeration(nodemap, "TriggerSource", di_line)
            try:
                self.set_enumeration(nodemap, "TriggerActivation", di_activation)
            except Exception as exc:
                logger.warning(f"Could not set TriggerActivation={di_activation}: {exc}")
            self.trigger_software = None
            logger.info(
                f"Camera configured for hardware trigger source={di_line} "
                f"activation={di_activation}"
            )
        else:
            self.set_enumeration(nodemap, "TriggerSource", "Software")
            self.trigger_software = st.PyICommand(nodemap.get_node("TriggerSoftware"))
            logger.info("Camera configured for software trigger mode")

    def _apply_camera_settings(self, config: dict) -> None:
        st = self._st
        nodemap = self.st_device.remote_port.nodemap
        try:
            exp_cfg = config.get("exposure", {})
            gain_cfg = config.get("gain", {})
            if "time" in exp_cfg:
                st.PyIFloat(nodemap.get_node("ExposureTime")).value = float(exp_cfg["time"])
                logger.info(f"Exposure time set to {exp_cfg['time']}")
            if "value" in gain_cfg:
                st.PyIFloat(nodemap.get_node("Gain")).value = float(gain_cfg["value"])
                logger.info(f"Gain set to {gain_cfg['value']}")
        except Exception:
            logger.exception("Failed to apply camera exposure/gain settings")

    def _flush_old_frames(self) -> None:
        st = self._st
        while True:
            try:
                with self.st_datastream.retrieve_buffer(timeout=self.flush_timeout_ms):
                    pass
            except st.PyStError:
                break

    def _buffer_to_image(self, buf) -> np.ndarray:
        if not buf.info.is_image_present:
            raise RuntimeError("Empty frame")
        st_image = buf.get_image()
        st_image = self.st_converter.convert(st_image)
        return np.ndarray(
            (st_image.height, st_image.width, 3),
            dtype=np.uint8,
            buffer=st_image.get_image_data(),
        ).copy()

    def capture(self) -> np.ndarray:
        if self.hardware_trigger:
            raise RuntimeError("Software capture is disabled while DI trigger mode is active")

        self._flush_old_frames()
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                logger.info(f"Capture attempt {attempt}/{self.max_retries}")
                try:
                    self.trigger_software.execute()
                except Exception as exc:
                    logger.warning(f"Software trigger failed: {exc}")
                with self.st_datastream.retrieve_buffer(timeout=self.read_timeout_ms) as buf:
                    return self._buffer_to_image(buf)
            except Exception as exc:
                last_error = exc
                logger.warning(f"Capture RETRY {attempt}/{self.max_retries}: {exc}")
                if attempt == 5:
                    logger.info("Resetting datastream to recover...")
                    self.st_device.acquisition_stop()
                    self.st_datastream.stop_acquisition()
                    time.sleep(0.05)
                    self.st_datastream.start_acquisition()
                    self.st_device.acquisition_start()
                    time.sleep(0.05)
        raise RuntimeError(f"Camera capture failed after multiple retries: {last_error}")

    def wait_hardware_frame(self, timeout_s: float) -> np.ndarray:
        if not self.hardware_trigger:
            raise RuntimeError("Hardware frame wait requires DI trigger mode")
        timeout_ms = max(1, int(float(timeout_s) * 1000))
        with self.st_datastream.retrieve_buffer(timeout=timeout_ms) as buf:
            return self._buffer_to_image(buf)

    def close(self) -> None:
        release_sentech_handles(self)
