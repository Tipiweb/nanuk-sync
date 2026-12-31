"""Reads a weight from a Polar Balance scale, on Linux, through BlueZ.

The scale wakes up when someone steps on it, connects to the computers and
watches that are paired with it, says one weight and hangs up a few seconds
later. It keeps no history and does not know who stands on it. So a weigh-in
is a wait: the computer keeps asking for a connection until the scale is there.

The weight comes in the standard Weight Measurement characteristic, except
for its unit: the standard counts in steps of 5 grams, this scale in steps of
100 grams, the resolution that it gives in its features. Other scales may
follow the standard here, so only this model is accepted.
"""

from __future__ import annotations

import select
import sys
import time
from collections.abc import Callable

from . import bluetooth
from .bluetooth import CHARACTERISTIC, DBUS, DBUS_PATH, DEVICE, PROPERTIES
from .device import DeviceError
from .i18n import t

ADAPTER = "org.bluez.Adapter1"
MEASUREMENT = "00002a9d-0000-1000-8000-00805f9b34fb"
NAME = "Polar Scale "

STEP = 0.1  # kilograms
POUNDS = 0x01  # flag: the weight is in pounds
FAILED = 0xFFFF  # the scale could not weigh

POLL = 0.2
SUBSCRIBE = 5.0  # seconds that the scale may take to show its services once connected


class _Bus(bluetooth._Bus):
    """A D-Bus connection that keeps what the scale says, whatever call is under way."""

    def __init__(self):
        self.connected = False
        self.values: list[tuple[str, bytes]] = []
        super().__init__()

    def _message(self, files: list[int]) -> tuple[int, dict, list]:
        message = super()._message(files)
        _, fields, values = message
        if fields.get(bluetooth.MEMBER) == "PropertiesChanged" and len(values) > 1:
            if values[0] == CHARACTERISTIC and "Value" in values[1]:
                self.values.append((fields[bluetooth.PATH], bytes(values[1]["Value"])))
            elif values[0] == DEVICE and "Connected" in values[1]:
                self.connected = bool(values[1]["Connected"])
        return message

    def waiting(self) -> bool:
        return bool(select.select([self._socket], [], [], POLL)[0])

    def next(self) -> tuple[int, dict, list]:
        """The next message. Call it when one is waiting."""
        try:
            return self._message([])
        except TimeoutError:
            raise DeviceError(t("error.bluetooth", reason=t("status.108"))) from None
        except OSError as e:
            raise DeviceError(t("error.bluetooth", reason=e.strerror)) from e

    def start(self, path: str, interface: str, member: str) -> int:
        """Send a call without waiting for its answer. Return its number."""
        self._serial += 1
        try:
            self._socket.sendall(bluetooth._call_message(self._serial, bluetooth.BLUEZ, path, interface, member, ()))
        except OSError as e:
            raise DeviceError(t("error.bluetooth", reason=e.strerror)) from e
        return self._serial


def _find(bus: _Bus) -> str | None:
    for path, device in sorted(bus.objects(DEVICE).items()):
        if device.get("Paired") and device.get("Name", "").startswith(NAME):
            return path
    return None


def paired() -> bool:
    """Whether a scale is paired with this computer, near or not."""
    if sys.platform != "linux":
        return False
    try:
        bus = _Bus()
        try:
            return _find(bus) is not None
        finally:
            bus.close()
    except DeviceError:
        return False


def kilograms(measurement: bytes) -> float | None:
    """The weight of a measurement, or None when the scale could not weigh."""
    if len(measurement) < 3:
        return None
    raw = int.from_bytes(measurement[1:3], "little")
    if raw in (0, FAILED):
        return None
    if measurement[0] & POUNDS:
        raise DeviceError(t("error.scale_pounds"))
    return round(raw * STEP, 1)


def weigh(seconds: float, stopped: Callable[[], bool] = lambda: False) -> float | None:
    """Wait until someone steps on the scale, and return the weight in kilograms.

    None when the time ran out, or when stopped() became true.
    """
    if sys.platform != "linux":
        raise DeviceError(t("error.scale_linux"))
    end = time.monotonic() + seconds

    def over() -> bool:
        return stopped() or time.monotonic() >= end

    bus = _Bus()
    try:
        if not any(adapter.get("Powered") for adapter in bus.objects(ADAPTER).values()):
            raise DeviceError(t("error.bluetooth_off"))
        path = _find(bus)
        if path is None:
            raise DeviceError(t("error.scale_unpaired"))
        # Before the connection: the weight can come at once.
        rule = f"type='signal',interface='{PROPERTIES}',member='PropertiesChanged',path_namespace='{path}'"
        bus.call(DBUS_PATH, DBUS, "AddMatch", rule, destination=DBUS)
        try:
            while not over():
                if _connect(bus, path, over) and (weight := _receive(bus, path, over)) is not None:
                    return weight
                if not over():
                    time.sleep(POLL)
            return None
        finally:
            _leave(bus, path)
    finally:
        bus.close()


def _connect(bus: _Bus, path: str, over: Callable[[], bool]) -> bool:
    """Ask for the connection. BlueZ answers when the scale wakes up, or gives up after a while."""
    serial = bus.start(path, DEVICE, "Connect")
    while not over():
        if bus.waiting():
            kind, fields, _ = bus.next()
            if kind in (bluetooth.RETURN, bluetooth.ERROR) and fields.get(bluetooth.REPLY_SERIAL) == serial:
                bus.connected = kind == bluetooth.RETURN
                return bus.connected
    return False


def _receive(bus: _Bus, path: str, over: Callable[[], bool]) -> float | None:
    """Subscribe to the weight and wait for it, until the scale hangs up."""
    source, subscribed = None, False
    limit = time.monotonic() + SUBSCRIBE
    while not over():
        if not subscribed:
            try:
                source = source or _source(bus, path)
                if source:
                    bus.call(source, CHARACTERISTIC, "StartNotify")
                    subscribed = True
            except DeviceError:
                if time.monotonic() >= limit:
                    raise
        while bus.values:
            origin, value = bus.values.pop(0)
            if origin == source and (weight := kilograms(value)) is not None:
                return weight
        if not bus.connected or (not subscribed and time.monotonic() >= limit):
            return None
        if bus.waiting():
            bus.next()
    return None


def _source(bus: _Bus, path: str) -> str | None:
    for name, characteristic in bus.objects(CHARACTERISTIC).items():
        if name.startswith(path + "/") and characteristic.get("UUID") == MEASUREMENT:
            return name
    return None


def _leave(bus: _Bus, path: str) -> None:
    """Hang up, or give up the connection that BlueZ still waits for."""
    try:
        bus.call(path, DEVICE, "Disconnect")
    except DeviceError:
        pass  # the scale has already gone
