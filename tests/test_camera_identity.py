import pytest

from sentech_camera_capture.camera import (
    connect_by_serial,
    macs_equal,
    normalize_mac,
    verify_identity,
)


class _Info:
    def __init__(self, serial, display_name="cam"):
        self.serial_number = serial
        self.display_name = display_name


class _Iface:
    def __init__(self, serials):
        self._serials = serials
        self.device_count = len(serials)

    def update_device_list(self):
        return None

    def get_device_info(self, idx):
        return _Info(self._serials[idx])

    def create_device_by_index(self, idx):
        return {"serial": self._serials[idx], "index": idx}


class _System:
    def __init__(self, serials):
        self.interface_count = 1
        self._iface = _Iface(serials)

    def get_interface(self, idx):
        return self._iface


def test_normalize_mac_from_sentech_integer():
    assert normalize_mac(233630185150967) == "d4:7c:44:31:d9:f7"


def test_macs_equal_accepts_colon_and_int():
    assert macs_equal("D4:7C:44:31:D9:F7", 233630185150967)


def test_serial_mismatch_fails_open():
    system = _System(["25C7813", "25C7668"])
    with pytest.raises(RuntimeError, match="not found"):
        connect_by_serial(system, "26GE182")


def test_serial_match_opens_requested_camera():
    system = _System(["25C7813", "26GE182"])
    device = connect_by_serial(system, "26GE182")
    assert device["serial"] == "26GE182"


def test_mac_mismatch_fails_open():
    with pytest.raises(RuntimeError, match="MAC mismatch"):
        verify_identity("26GE182", "aa:bb:cc:dd:ee:ff", "26GE182", "d4:7c:44:31:d9:f7")


def test_serial_and_mac_match():
    verify_identity("26GE182", 233630185150967, "26GE182", "d4:7c:44:31:d9:f7")
