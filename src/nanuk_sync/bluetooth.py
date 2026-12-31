"""Bluetooth transport of recent watches, on Linux, through BlueZ. It only reads.

The requests are those of the USB port, in packets that hold one byte, then a
part of the message:

    bit 0      0 = first packet of a message, 1 = a following one
    bits 1-2   0 = a 16-bit status code follows, 1 = last packet, 3 = more follow
    bits 4-7   packet number, from 0 to 15 and again

BlueZ, the Bluetooth service of Linux, is asked over D-Bus to connect to a
watch that is already paired. It then hands over one socket for each
direction, where each read or write is one packet. _Bus speaks just enough
D-Bus for that: calls whose arguments are texts, bytes or an empty dictionary.

The watch hangs up after a minute unless a sync is announced to it. So a
connection starts and ends with the messages below, and in between the link
refuses to send anything but a read. A message close to those erases
the watch: they are written out whole, and no code here builds another one.

The identifiers and the shape of the packets were learned by reading the
public source of Polar's BLE SDK, whose license is not compatible with MIT.
No code from it is included, and none may be added.
"""

from __future__ import annotations

import os
import re
import socket
import struct
import sys
import time

from . import wire
from .device import GET, DeviceError, Port, StatusError, _Link
from .i18n import t

SYSTEM_BUS = "/var/run/dbus/system_bus_socket"

BLUEZ = "org.bluez"
DEVICE = "org.bluez.Device1"
CHARACTERISTIC = "org.bluez.GattCharacteristic1"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
DBUS = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"

REQUESTS = "fb005c51-02e7-f387-1cad-8acd2d8df0c8"  # also carries the responses
NOTIFICATIONS = "fb005c52-02e7-f387-1cad-8acd2d8df0c8"

TO_WATCH = "fb005c53-02e7-f387-1cad-8acd2d8df0c8"

ASK_SYNC = bytes.fromhex("0d80")  # a query, which the watch answers: may a sync start?
# Whole packets: 02 (first and last packet), the number of the message, its parameters.
OPEN_SESSION, START_SYNC = bytes.fromhex("0208"), bytes.fromhex("0200")
SYNC_COMPLETED, SYNC_NOT_COMPLETED = bytes.fromhex("02010801"), bytes.fromhex("02010800")
CLOSE_SESSION = bytes.fromhex("0209")

# "Polar Grit X Pro 1234ABCD": the number is the serial number that USB gives.
# A Polar scale has the same kind of name, and scale.py reads it.
NAME = re.compile(r"(Polar (?!Scale ).+) ([0-9A-F]{8})")

STATUS, LAST, MORE = 0, 1, 3
PACKET_OVERHEAD = 3 + 1  # Bluetooth's own header, then ours

BUS_TIMEOUT = 40.0  # seconds; longer than BlueZ takes to give up a connection
ANSWER_TIMEOUT = 30.0
POLL = 0.2
READS = 3  # times that a file is asked for, when a packet of it is lost

CALL, RETURN, ERROR = 1, 2, 3
PATH, INTERFACE, MEMBER, ERROR_NAME, REPLY_SERIAL, DESTINATION, SIGNATURE = 1, 2, 3, 4, 5, 6, 8

NUMBERS = {"y": "B", "b": "I", "n": "h", "q": "H", "i": "i", "u": "I", "x": "q", "t": "Q", "d": "d", "h": "I"}


class _Reader:
    """Reads D-Bus values, given their signature."""

    def __init__(self, data: bytes, pos: int = 0):
        self.data, self.pos = data, pos
        self.order = ">" if data[:1] == b"B" else "<"

    def _align(self, size: int) -> None:
        self.pos += -self.pos % size

    def _number(self, code: str) -> int | float:
        size = struct.calcsize("=" + code)
        self._align(size)
        value = struct.unpack_from(self.order + code, self.data, self.pos)[0]
        self.pos += size
        return value

    def _text(self, size: int) -> str:
        value = self.data[self.pos : self.pos + size].decode()
        self.pos += size + 1  # and a zero byte
        return value

    def values(self, signature: str) -> list:
        """All the values of a signature."""
        found = []
        while signature:
            value, signature = self._value(signature)
            found.append(value)
        return found

    def _value(self, signature: str) -> tuple:
        """The first value of a signature, and the signature of the others."""
        kind, rest = signature[0], signature[1:]
        if kind in NUMBERS:
            return self._number(NUMBERS[kind]), rest
        if kind in "so":
            return self._text(self._number("I")), rest
        if kind == "g":
            return self._text(self._number("B")), rest
        if kind == "v":
            return self.values(self._text(self._number("B")))[0], rest
        if kind == "a":
            size = self._number("I")
            item, rest = self._split(rest)
            self._align(8 if item[0] in "({xtd" else 4 if item[0] in "sobiuah" else 2 if item[0] in "nq" else 1)
            end = self.pos + size
            found = []
            while self.pos < end:
                found.append(self._value(item)[0])
            return dict(found) if item[0] == "{" else found, rest
        inside, rest = self._split(signature)  # ( or {
        self._align(8)
        return self.values(inside[1:-1]), rest

    @staticmethod
    def _split(signature: str) -> tuple[str, str]:
        """The first complete type of a signature, and the rest."""
        depth = 0
        for i, c in enumerate(signature):
            depth += (c in "({") - (c in ")}")
            if c != "a" and not depth:
                return signature[: i + 1], signature[i + 1 :]
        raise ValueError(f"signature {signature}")


def _text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack("<I", len(raw)) + raw + b"\0"


def _pad(data: bytes | bytearray, size: int) -> bytes:
    return bytes(-len(data) % size)


def _call_message(serial: int, destination: str, path: str, interface: str, member: str, args: tuple) -> bytes:
    body, signature = bytearray(), ""
    for arg in args:
        body += _pad(body, 4)
        if isinstance(arg, str):
            body += _text(arg)
            signature += "s"
        elif isinstance(arg, bytes):
            body += struct.pack("<I", len(arg)) + arg
            signature += "ay"
        else:  # an empty dictionary of options
            body += struct.pack("<I", 0)
            body += _pad(body, 8)
            signature += "a{sv}"
    fields = bytearray()
    for number, kind, value in (
        (PATH, "o", path),
        (INTERFACE, "s", interface),
        (MEMBER, "s", member),
        (DESTINATION, "s", destination),
    ):
        fields += _pad(fields, 8) + bytes([number, 1, ord(kind), 0]) + _text(value)
    if signature:
        fields += _pad(fields, 8) + bytes([SIGNATURE, 1, ord("g"), 0, len(signature)]) + signature.encode() + b"\0"
    head = struct.pack("<cBBBIII", b"l", CALL, 0, 1, len(body), serial, len(fields)) + fields
    return head + _pad(head, 8) + body


class _Bus:
    """A connection to D-Bus that makes one call at a time."""

    def __init__(self):
        self._serial = 0
        self.departure: str | None = None  # why the watch left, once BlueZ has said it
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.settimeout(BUS_TIMEOUT)
        try:
            self._socket.connect(SYSTEM_BUS)
            self._socket.sendall(b"\0")
            self._negotiate(f"AUTH EXTERNAL {str(os.getuid()).encode().hex()}", "OK")
            self._negotiate("NEGOTIATE_UNIX_FD", "AGREE_UNIX_FD")
            self._socket.sendall(b"BEGIN\r\n")
            self.call(DBUS_PATH, DBUS, "Hello", destination=DBUS)
        except OSError as e:
            self.close()
            raise DeviceError(t("error.bluetooth", reason=e.strerror or e)) from e
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._socket.close()

    def _negotiate(self, command: str, expected: str) -> None:
        self._socket.sendall(command.encode() + b"\r\n")
        line = b""
        while not line.endswith(b"\r\n"):
            byte = self._socket.recv(1)
            if not byte:
                break
            line += byte
        if not line.startswith(expected.encode()):
            raise DeviceError(t("error.bluetooth", reason=f"D-Bus: {line.decode('ascii', 'replace').strip()}"))

    def _take(self, size: int, files: list[int]) -> bytes:
        data = b""
        while len(data) < size:
            chunk, found, _, _ = socket.recv_fds(self._socket, size - len(data), 16, socket.MSG_CMSG_CLOEXEC)
            files += found
            if not chunk:
                raise DeviceError(t("error.bluetooth", reason="D-Bus: closed"))
            data += chunk
        return data

    def _message(self, files: list[int]) -> tuple[int, dict, list]:
        """The next message: its type, its header fields and its values."""
        head = self._take(16, files)
        order = ">" if head[:1] == b"B" else "<"
        body, _, fields = struct.unpack(order + "III", head[4:])
        data = head + self._take(fields + -fields % 8 + body, files)
        reader = _Reader(data, 12)
        found = dict(reader._value("a(yv)")[0])
        reader._align(8)
        return head[1], found, reader.values(found.get(SIGNATURE, ""))

    def call(
        self, path: str, interface: str, member: str, *args, destination: str = BLUEZ
    ) -> tuple[list, list[socket.socket]]:
        """Call a method. Return its values, and the sockets that came with them."""
        self._serial += 1
        files: list[int] = []
        try:
            self._socket.sendall(_call_message(self._serial, destination, path, interface, member, args))
            while True:
                kind, fields, values = self._message(files)
                if kind in (RETURN, ERROR) and fields.get(REPLY_SERIAL) == self._serial:
                    break  # anything else is a signal, or the late answer to a call that was given up
                if fields.get(MEMBER) == "Disconnected" and fields.get(INTERFACE) == DEVICE:
                    self.departure = str(values[-1])
            if kind == ERROR:
                raise DeviceError(t("error.bluetooth", reason=values[0] if values else fields.get(ERROR_NAME)))
            found = []
            while files:
                found.append(socket.socket(fileno=files[0]))
                files.pop(0)
            return values, found
        except TimeoutError:
            raise DeviceError(t("error.bluetooth", reason=t("status.108"))) from None
        except OSError as e:
            raise DeviceError(t("error.bluetooth", reason=e.strerror)) from e
        except (struct.error, ValueError, IndexError, TypeError) as e:
            raise DeviceError(t("error.bluetooth", reason=f"D-Bus: {e}")) from e
        finally:
            for number in files:
                os.close(number)

    def objects(self, interface: str) -> dict[str, dict]:
        """The properties of each BlueZ object that has this interface."""
        values, _ = self.call("/", OBJECTS, "GetManagedObjects")
        return {path: found[interface] for path, found in values[0].items() if interface in found}

    def flag(self, path: str, name: str) -> bool:
        return bool(self.call(path, PROPERTIES, "Get", DEVICE, name)[0][0])

    def watch_departure(self, path: str) -> None:
        """Ask to be told why this device leaves. Older versions of BlueZ do not say it."""
        rule = f"type='signal',interface='{DEVICE}',member='Disconnected',path='{path}'"
        self.call(DBUS_PATH, DBUS, "AddMatch", rule, destination=DBUS)

    def why_it_left(self, path: str) -> str:
        """The reason given by BlueZ, which can come a moment after the end of the sockets."""
        try:
            for _ in range(10):
                self.flag(path, "Connected")  # any call also reads the signals that wait
                if self.departure:
                    return self.departure
                time.sleep(POLL)
        except DeviceError:
            pass
        return t("status.other")


def find_ports() -> list[Port]:
    """The paired watches, near or not."""
    if sys.platform != "linux":
        raise DeviceError(t("error.bluetooth_linux"))
    bus = _Bus()
    try:
        ports = []
        for path, device in sorted(bus.objects(DEVICE).items()):
            if device.get("Paired") and (name := NAME.fullmatch(device.get("Name", ""))):
                ports.append(Port(path, name[1], name[2], bluetooth=True))
        return ports
    finally:
        bus.close()


def _check_read_only(message: bytes) -> None:
    head = int.from_bytes(message[:2], "little")
    # Every field 1 is checked: with a repeated field, a decoder keeps the last one.
    if (
        head & 0x8000
        or len(message) != 2 + head
        or [f.value for f in wire.parse(message[2:]) if f.number == 1] != [GET]
    ):
        raise DeviceError(t("error.bluetooth_read_only"))


class _LostPacket(DeviceError):
    """A part of the answer is missing; the rest of it was read and dropped."""


class _BleLink(_Link):
    """The file protocol over the two sockets of BlueZ."""

    def __init__(
        self,
        incoming: socket.socket,
        outgoing: socket.socket,
        mtu: int,
        timeout: float,
        on_close=None,
        why_it_left=lambda: t("status.other"),
    ):
        super().__init__(timeout)
        self._incoming, self._outgoing, self._on_close = incoming, outgoing, on_close
        self._why_it_left = why_it_left
        self._size = mtu - PACKET_OVERHEAD
        incoming.settimeout(timeout)
        outgoing.settimeout(timeout)

    def close(self) -> None:
        on_close, self._on_close = self._on_close, None
        try:
            if on_close:
                on_close(self.completed)  # first: the end of the sync is told while the watch is still listened to
        finally:
            self._incoming.close()
            self._outgoing.close()

    def ask_sync(self) -> None:
        self._request(ASK_SYNC)

    def exchange(self, message: bytes) -> bytes:
        _check_read_only(message)
        for _ in range(READS - 1):
            try:
                return self._request(message)
            except _LostPacket:
                pass  # reading again changes nothing on the watch
        return self._request(message)

    def _request(self, message: bytes) -> bytes:
        try:
            self._send(message)
            return self._receive()
        except TimeoutError:
            raise DeviceError(t("error.timeout")) from None
        except ConnectionError:
            raise DeviceError(t("error.bluetooth_lost", reason=self._why_it_left())) from None
        except OSError as e:
            raise DeviceError(t("error.io", reason=e.strerror)) from e

    def _send(self, message: bytes) -> None:
        chunks = [message[i : i + self._size] for i in range(0, len(message), self._size)]
        for i, chunk in enumerate(chunks):
            status = LAST if i == len(chunks) - 1 else MORE
            self._outgoing.send(bytes([(i & 0xF) << 4 | status << 1 | (i > 0)]) + chunk)

    def _receive(self) -> bytes:
        response = bytearray()
        number, status = 0, MORE
        while status == MORE:
            packet = self._incoming.recv(4096)
            if not packet:
                raise ConnectionResetError
            following, status = packet[0] & 1, packet[0] >> 1 & 3
            if packet[0] >> 4 != number & 0xF or following != (number > 0):
                # The end of this answer must not be taken for the next one. If it is the end that was lost,
                # the wait runs out and the copy stops.
                while status == MORE and (rest := self._incoming.recv(4096)):
                    status = rest[0] >> 1 & 3
                raise _LostPacket(t("error.protocol", detail=f"packet 0x{packet[0]:02x} at position {number}"))
            if status == STATUS:
                if len(packet) < 3:
                    raise DeviceError(t("error.protocol", detail="status without a code"))
                if code := int.from_bytes(packet[1:3], "little"):
                    raise StatusError(code)
            elif status in (LAST, MORE):
                response += packet[1:]
            else:
                raise DeviceError(t("error.protocol", detail=f"packet status {status}"))
            number += 1
        return bytes(response)


def open_link(path: str) -> _BleLink:
    """Connect to a watch found by find_ports()."""
    bus = _Bus()
    ours = announced = False
    sockets: list[socket.socket] = []

    def tell(message: bytes) -> None:
        bus.call(found[TO_WATCH], CHARACTERISTIC, "WriteValue", message, {})

    def leave(completed: bool = False) -> None:
        """End the sync, close what was opened here, and leave a connection that was there before."""
        untold = None
        try:
            if announced:
                if completed:
                    tell(SYNC_COMPLETED)
                else:
                    tell(SYNC_NOT_COMPLETED)
                tell(CLOSE_SESSION)
        except DeviceError as e:
            untold = e
        try:
            if ours:
                bus.call(path, DEVICE, "Disconnect")
        except DeviceError:
            pass  # the watch has already left
        finally:
            bus.close()
        if completed and untold:  # after a copy that failed, its own error says more
            raise DeviceError(t("error.bluetooth_end", reason=untold))

    try:
        bus.watch_departure(path)
        if not bus.flag(path, "Connected"):
            ours = True
            try:
                bus.call(path, DEVICE, "Connect")
            except DeviceError as e:
                raise DeviceError(t("error.bluetooth_connect", reason=e)) from e
        deadline = time.monotonic() + BUS_TIMEOUT
        while not bus.flag(path, "ServicesResolved"):
            if time.monotonic() > deadline:
                raise DeviceError(t("error.timeout"))
            time.sleep(POLL)
        found = {c["UUID"]: p for p, c in bus.objects(CHARACTERISTIC).items() if p.startswith(path + "/")}
        if not {REQUESTS, NOTIFICATIONS, TO_WATCH} <= found.keys():
            raise DeviceError(t("error.bluetooth_files"))
        _, received = bus.call(found[REQUESTS], CHARACTERISTIC, "AcquireNotify", {})
        sockets += received
        # Listened to because Polar's own software does so before its first request; the content is not used.
        # It lasts as long as the connection to D-Bus.
        bus.call(found[NOTIFICATIONS], CHARACTERISTIC, "StartNotify")
        values, received = bus.call(found[REQUESTS], CHARACTERISTIC, "AcquireWrite", {})
        sockets += received
        if len(sockets) != 2:
            raise DeviceError(t("error.bluetooth_files"))
        link = _BleLink(
            *sockets, mtu=values[1], timeout=ANSWER_TIMEOUT, on_close=leave, why_it_left=lambda: bus.why_it_left(path)
        )
        link.ask_sync()
        announced = True  # from here on, the end is told whatever happens
        tell(OPEN_SESSION)
        tell(START_SYNC)
        return link
    except BaseException:
        try:
            leave()
        finally:
            for opened in sockets:
                opened.close()
        raise
