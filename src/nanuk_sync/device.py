"""USB transports and file protocol (PSFTP) of Polar watches.

Recent watches show up as a CDC-ACM serial port. Each frame is:

    byte 0     flags: 1 = first frame, 2 = notification, 4 = data, 8 = more follows
    byte 1-2   payload length, little endian
    byte 3...  payload

A frame whose flags are exactly 1 carries a status code instead of data.
Longer messages are split into frames of 512 bytes; after each frame flagged
"more", the receiver asks for the next one with an empty frame flagged 8 (the
watch also sets the "first" bit on the first one).

Older devices (Loop, M400, V800...) use HID reports of 64 bytes:

    byte 0     report id: 1 to the device, 0x11 from it
    byte 1     (payload length + 1) << 2, plus 1 = more follows, 2 = notification
    byte 2     packet number, from 0
    byte 3...  payload; a response starts with a 16-bit status code

A message ends with an extra zero byte, which counts in the payload length.
Each packet flagged "more" is acknowledged with its number.

On macOS, macos.py finds the devices and opens them; the protocol code in
this module is shared, only the transports differ. bluetooth.py does the same
for recent watches over Bluetooth, on Linux and for reading only.
"""

from __future__ import annotations

import fcntl
import glob
import os
import select
import sys
import termios
import time
import tty
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Self

from . import wire
from .data import Msg
from .i18n import catalog, t

VENDOR_ID = "0da4"

FIRST, NOTIFICATION, DATA, MORE = 1, 2, 4, 8

MAX_PAYLOAD = 512 - 3
HID_PACKET = 64
HID_PAYLOAD = HID_PACKET - 3

# System busy, and wait for idling: the Loop 2 answers this after a date change.
BUSY = (202, 208)
BUSY_RETRIES = 10
BUSY_DELAY = 1.0  # seconds

GET, PUT, MERGE, REMOVE = range(4)

ASK_MORE = bytes([MORE, 0, 0])

QUERY_SET_SYSTEM_TIME = 1
QUERY_SET_LOCAL_TIME = 3
QUERY_GET_LOCAL_TIME = 4
QUERY_GET_DISK_SPACE = 5
QUERY_GET_BATTERY = 8


class DeviceError(Exception):
    """Communication with the watch failed."""


class StatusError(DeviceError):
    """The watch refused a request."""

    def __init__(self, code: int):
        self.code = code
        key = f"status.{code}"
        super().__init__(t("error.status", reason=t(key if key in catalog("en") else "status.other"), code=code))


def _date_time(value: datetime) -> list[wire.Field]:
    return [
        wire.message(1, [wire.uint(1, value.year), wire.uint(2, value.month), wire.uint(3, value.day)]),
        wire.message(
            2,
            [
                wire.uint(1, value.hour),
                wire.uint(2, value.minute),
                wire.uint(3, value.second),
                wire.uint(4, value.microsecond // 1000),
            ],
        ),
    ]


def system_datetime(value: datetime, trusted: int = 1) -> list[wire.Field]:
    """PbSystemDateTime: UTC time and its trusted mark."""
    return [*_date_time(value.astimezone(UTC)), wire.uint(3, trusted)]


@dataclass
class Entry:
    name: str
    size: int

    @property
    def is_dir(self) -> bool:
        return self.name.endswith("/")


@dataclass
class Port:
    path: str
    product: str
    serial: str
    hid: bool = False
    bluetooth: bool = False


def _sysfs(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def _usb_port(device: str, usb: str, hid: bool) -> Port:
    product = _sysfs(f"{usb}/product")
    return Port("/dev/" + os.path.basename(device), product, _sysfs(f"{usb}/serial") or product, hid)


def find_ports() -> list[Port]:
    """The connected watches, as serial ports and HID devices."""
    if sys.platform == "darwin":
        from . import macos

        return macos.find_ports()
    ports = []
    for device in sorted(glob.glob("/sys/class/tty/ttyACM*")):
        usb = os.path.dirname(os.path.realpath(f"{device}/device"))
        if _sysfs(f"{usb}/idVendor") == VENDOR_ID:
            ports.append(_usb_port(device, usb, hid=False))
    for device in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        # .../<usb device>/<interface>/<hid device>
        usb = os.path.dirname(os.path.dirname(os.path.realpath(f"{device}/device")))
        if _sysfs(f"{usb}/idVendor") == VENDOR_ID:
            ports.append(_usb_port(device, usb, hid=True))
    return ports


class _Link:
    """An open device, with time limits."""

    completed = False  # whether all that was wanted is done, for a device that is told so at the end

    def __init__(self, timeout: float):
        self.timeout = timeout
        self.notifications: list[bytes] = []
        self._buffer = bytearray()

    def close(self) -> None:
        pass

    def exchange(self, message: bytes) -> bytes:
        raise NotImplementedError


class _FileLink(_Link):
    """A device opened as a file: a serial port or a hidraw node."""

    def __init__(self, path: str, timeout: float):
        super().__init__(timeout)
        try:
            self._fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            raise DeviceError(t("error.open", path=path, reason=e.strerror)) from e
        try:
            self._lock()
            self._prepare()
        except (OSError, termios.error) as e:
            os.close(self._fd)
            raise DeviceError(t("error.use", path=path, reason=e)) from e

    def _lock(self) -> None:
        """Keep another process from talking to the watch at the same time."""
        fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _prepare(self) -> None:
        pass

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def _write(self, data: bytes) -> None:
        deadline = time.monotonic() + self.timeout
        view = memoryview(data)
        while view:
            if not select.select([], [self._fd], [], max(0, deadline - time.monotonic()))[1]:
                raise DeviceError(t("error.timeout"))
            try:
                view = view[os.write(self._fd, view) :]
            except OSError as e:
                raise DeviceError(t("error.io", reason=e.strerror)) from e

    def _read_exactly(self, size: int) -> bytes:
        deadline = time.monotonic() + self.timeout
        while len(self._buffer) < size:
            if not select.select([self._fd], [], [], max(0, deadline - time.monotonic()))[0]:
                raise DeviceError(t("error.timeout"))
            try:
                chunk = os.read(self._fd, 65536)
            except OSError as e:
                raise DeviceError(t("error.io", reason=e.strerror)) from e
            if not chunk:
                raise DeviceError(t("error.disconnected"))
            self._buffer += chunk
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data


class _SerialLink(_FileLink):
    def _prepare(self) -> None:
        self._notification = bytearray()
        tty.setraw(self._fd)
        termios.tcflush(self._fd, termios.TCIOFLUSH)

    def _read_frame(self) -> tuple[int, bytes]:
        header = self._read_exactly(3)
        return header[0], self._read_exactly(int.from_bytes(header[1:], "little"))

    def _receive(self) -> tuple[int, bytes]:
        """Return the next frame that is not a notification."""
        while True:
            flags, payload = self._read_frame()
            if flags == FIRST:
                code = int.from_bytes(payload[:2], "little")
                if code:
                    raise StatusError(code)
                return flags, b""
            if flags & 0xF0 or not flags & (DATA | MORE):
                raise DeviceError(t("error.protocol", detail=f"frame flags 0x{flags:02x}"))
            if not flags & NOTIFICATION:
                return flags, payload
            if flags & FIRST:
                self._notification.clear()
            self._notification += payload
            if flags & MORE:
                self._write(ASK_MORE)
            else:
                self.notifications.append(bytes(self._notification))

    def exchange(self, message: bytes) -> bytes:
        chunks = [message[i : i + MAX_PAYLOAD] for i in range(0, len(message), MAX_PAYLOAD)]
        for i, chunk in enumerate(chunks):
            last = i == len(chunks) - 1
            flags = DATA | (0 if i else FIRST) | (0 if last else MORE)
            self._write(bytes([flags]) + len(chunk).to_bytes(2, "little") + chunk)
            if not last:
                flags, payload = self._receive()
                if flags & DATA or not flags & MORE or payload:
                    raise DeviceError(t("error.protocol", detail="did not ask for the rest of the message"))
        response = bytearray()
        while True:
            flags, payload = self._receive()
            response += payload
            if not flags & MORE:
                return bytes(response)
            self._write(ASK_MORE)


class _HidLink(_FileLink):
    """The 64-byte packet protocol of older devices, here over a hidraw file.

    macos.py shares this protocol and overrides only _write_packet and
    _read_packet, to talk to IOKit instead of a file.
    """

    def _write_packet(self, packet: bytes) -> None:
        self._write(packet)

    def _read_packet(self) -> bytes:
        return self._read_exactly(HID_PACKET)

    def _send(self, payload: bytes, more: bool, number: int) -> None:
        packet = bytes([1, len(payload) + 1 << 2 | more, number & 0xFF]) + payload
        self._write_packet(packet.ljust(HID_PACKET, b"\0"))

    def _receive(self, number: int) -> tuple[bool, bytes]:
        """Return the next packet that is not a notification."""
        while True:
            packet = self._read_packet()
            size = (packet[1] >> 2) - 1
            if packet[0] != 0x11 or not 0 <= size <= HID_PAYLOAD:
                raise DeviceError(t("error.protocol", detail=f"packet {packet[:3].hex()}"))
            more, payload = bool(packet[1] & 1), packet[3 : 3 + size]
            if packet[1] & 2:
                self.notifications.append(payload[:-1])
                continue
            if packet[2] != number & 0xFF:
                raise DeviceError(t("error.protocol", detail=f"packet {packet[2]} instead of {number & 0xFF}"))
            return more, payload

    def exchange(self, message: bytes) -> bytes:
        message += b"\0"
        chunks = [message[i : i + HID_PAYLOAD] for i in range(0, len(message), HID_PAYLOAD)]
        for number, chunk in enumerate(chunks):
            more = number < len(chunks) - 1
            self._send(chunk, more, number)
            if more and self._receive(number) != (True, b""):
                raise DeviceError(t("error.protocol", detail="did not ask for the rest of the message"))
        response = bytearray()
        number, more = 0, True
        while more:
            more, payload = self._receive(number)
            if number == 0 and (code := int.from_bytes(payload[:2], "little")):
                raise StatusError(code)
            response += payload
            if more:
                self._send(b"", True, number)
            number += 1
        return bytes(response[2:-1])


class Watch:
    def __init__(self, path: str, hid: bool = False, timeout: float = 10.0, bluetooth: bool = False):
        if bluetooth:
            from . import bluetooth as ble

            self._link = ble.open_link(path)
        elif sys.platform == "darwin":
            from . import macos

            self._link = macos.open_link(path, hid, timeout)
        else:
            self._link = (_HidLink if hid else _SerialLink)(path, timeout)

    @property
    def notifications(self) -> list[bytes]:
        return self._link.notifications

    def __enter__(self) -> Self:
        return self

    def __exit__(self, error, *_) -> None:
        self._link.completed = error is None
        self.close()

    def close(self) -> None:
        self._link.close()

    def _exchange(self, message: bytes) -> bytes:
        """Send a request, and again while the device is busy: a refused request had no effect."""
        for _ in range(BUSY_RETRIES):
            try:
                return self._link.exchange(message)
            except StatusError as e:
                if e.code not in BUSY:
                    raise
                time.sleep(BUSY_DELAY)
        return self._link.exchange(message)

    def _operation(self, command: int, path: str, data: bytes = b"") -> bytes:
        header = wire.serialize([wire.uint(1, command), wire.text(2, path)])
        return self._exchange(len(header).to_bytes(2, "little") + header + data)

    def query(self, query_id: int, params: bytes = b"") -> bytes:
        return self._exchange((query_id | 0x8000).to_bytes(2, "little") + params)

    def read(self, path: str) -> bytes:
        return self._operation(GET, path)

    def write(self, path: str, data: bytes) -> None:
        self._operation(PUT, path, data)

    def remove(self, path: str) -> None:
        self._operation(REMOVE, path)

    def listdir(self, path: str) -> list[Entry]:
        if not path.endswith("/"):
            path += "/"
        try:
            entries = []
            for field in wire.parse(self.read(path)):
                if field.number != 1 or field.wire != wire.BYTES:
                    continue
                values = {f.number: f.value for f in wire.parse(field.value)}
                entries.append(Entry(values[1].decode(), values.get(2, 0)))
        except (wire.WireError, KeyError, AttributeError, UnicodeDecodeError):
            raise DeviceError(t("error.protocol", detail=f"listing of {path}")) from None
        return entries

    def battery(self) -> int | None:
        return Msg(self.query(QUERY_GET_BATTERY)).int(1)

    def disk(self) -> tuple[int, int]:
        """Return (free, total) bytes."""
        try:
            m = Msg(self.query(QUERY_GET_DISK_SPACE))
            return m.int(1) * m.int(3), m.int(1) * m.int(2)
        except (wire.WireError, TypeError):
            raise DeviceError(t("error.protocol", detail="disk space")) from None

    def clock(self) -> datetime:
        return self._parse_clock(self.query(QUERY_GET_LOCAL_TIME))

    @staticmethod
    def _parse_clock(raw: bytes) -> datetime:
        # Same layout as PbLocalDateTime, except that the offset is field 3.
        try:
            m = Msg(raw)
            day, clock = m.msg(1), m.msg(2)
            return datetime(
                day.int(1), day.int(2), day.int(3), clock.int(1, 0), clock.int(2, 0), clock.int(3, 0),
                tzinfo=timezone(timedelta(minutes=m.int(3, 0))),
            )  # fmt: skip
        except (wire.WireError, TypeError, ValueError):
            raise DeviceError(t("error.protocol", detail="clock")) from None

    def set_clock(self, now: datetime) -> None:
        """Set the watch to a timezone-aware time."""
        if now.tzinfo is None:
            raise ValueError("the time must have a time zone")
        self.query(QUERY_SET_SYSTEM_TIME, wire.serialize(system_datetime(now)))
        offset = int(now.utcoffset().total_seconds() // 60)
        self.query(QUERY_SET_LOCAL_TIME, wire.serialize([*_date_time(now), wire.uint(3, offset)]))
