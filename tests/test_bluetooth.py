"""Tests for bluetooth.py: a simulated BlueZ on a real D-Bus-like socket, and the watch of tests/fake.py behind it.

What only a real watch can tell is how long it takes, and what it does when it is busy or out of reach.
"""

import json
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import FakeWatch

from nanuk_sync import bluetooth, cli, i18n, wire
from nanuk_sync.device import DeviceError, Port, StatusError, Watch
from nanuk_sync.sync import SETTLED_FILE, pull

SERIAL = "1234ABCD"
WATCH = "/org/bluez/hci0/dev_00_00_00_00_00_01"
SMALL, LARGE = 23, 232
ASK = b"\x0d\x80"
BEGIN = [b"\x02\x08", b"\x02\x00"]
END = [b"\x02\x01\x08\x01", b"\x02\x09"]
STOPPED = [b"\x02\x01\x08\x00", b"\x02\x09"]  # not completed


def pack(signature, value, data=b""):
    """D-Bus values after the ones already in data. Variants are written (signature, value)."""

    def align(size):
        return bytes(-len(data) % size)

    kind = signature[0]
    if kind in "so":
        return data + align(4) + struct.pack("<I", len(value.encode())) + value.encode() + b"\0"
    if kind == "g":
        return data + bytes([len(value)]) + value.encode() + b"\0"
    if kind in "buh":
        return data + align(4) + struct.pack("<I", value)
    if kind == "q":
        return data + align(2) + struct.pack("<H", value)
    if kind == "y":
        return data + bytes([value])
    if kind == "v":
        return pack(value[0], value[1], pack("g", value[0], data))
    assert kind == "a", signature
    start = data + align(4) + bytes(4)
    first = start + bytes(-len(start) % (8 if signature[1] in "({" else 4))
    data = first
    for item in value.items() if isinstance(value, dict) else value:
        if signature[1] in "({":
            data += align(8)
            for part, one in zip(parts(signature[2:-1]), item, strict=True):
                data = pack(part, one, data)
        else:
            data = pack(signature[1:], item, data)
    return data[: len(start) - 4] + struct.pack("<I", len(data) - len(first)) + data[len(start) :]


def parts(signature):
    while signature:
        one, signature = bluetooth._Reader._split(signature)
        yield one


class FakeBleWatch(FakeWatch):
    """The same files behind Bluetooth packets, on the sockets that BlueZ gives."""

    def __init__(self, files=None, mtu=LARGE):
        self.mtu, self.size = mtu, mtu - 4
        self.received = 0  # packets
        self.lists = []
        self.lose = None  # position of a response packet that never arrives
        self.losses = 99  # how many times
        self.refuse = {}  # status code by path
        self.gone = self.closed = False
        self.leave_after = None  # number of requests answered before the watch goes away
        super().__init__(files)

    def connect(self):
        """The two ends for the computer, as BlueZ hands them over: each write arrives as one packet."""
        self.closed = False
        air, outgoing = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.back, incoming = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        threading.Thread(target=self._serve, args=(air, self.back), daemon=True).start()
        return incoming, outgoing

    def _serve(self, air, back):
        with air, back:
            message, number = b"", 0
            while packet := air.recv(4096):
                self.received += 1
                assert len(packet) <= self.size + 1
                assert packet[0] & 1 == (number > 0) and packet[0] >> 4 == number & 0xF
                message, number = message + packet[1:], number + 1
                if packet[0] >> 1 & 3 == 3:
                    continue
                if self.leave_after is not None:
                    self.leave_after -= 1
                    if self.leave_after < 0:
                        self.gone = True
                        return
                self._answer(message)
                message, number = b"", 0
            self.closed = True

    def _answer(self, message):
        if message[1] & 0x80:
            self.queries.append(message)
            if status := self.refuse.get(message):
                self._status(status)
            else:
                self._reply(b"")
            return
        path = {f.number: f.value for f in wire.parse(message[2:])}[2].decode()
        if path.endswith("/"):
            self.lists.append(path)
        if path in self.refuse:
            self._status(self.refuse[path])
        else:
            super()._answer(message)

    def _status(self, code):
        self.back.send(b"\0" + code.to_bytes(2, "little"))

    def _reply(self, data):
        chunks = [data[i : i + self.size] for i in range(0, len(data), self.size)] or [b""]
        for i, chunk in enumerate(chunks):
            status = 1 if i == len(chunks) - 1 else 3
            if i == self.lose and self.losses:
                self.losses -= 1
            else:
                self.back.send(bytes([(i & 0xF) << 4 | status << 1 | (i > 0)]) + chunk)


class FakeBluez:
    """The part of BlueZ, and of the D-Bus daemon, that Nanuk talks to."""

    def __init__(self, path, watch):
        self.watch = watch
        self.calls = []
        self.connected = False
        self.unreachable = False
        self.reason = "Connection terminated by remote user"  # None: an older BlueZ, which does not say it
        self.told = []  # what was written to the watch besides requests
        self.files = True  # whether the watch shows its file service
        self.devices = {
            WATCH: {"Name": ("s", f"Polar Grit X Pro {SERIAL}"), "Paired": ("b", 1), "UUIDs": ("as", ["180f", "feee"])},
            WATCH[:-1] + "2": {"Name": ("s", "Polar Vantage V3 00000002"), "Paired": ("b", 0)},
            WATCH[:-1] + "3": {"Name": ("s", "A keyboard"), "Paired": ("b", 1)},
            WATCH[:-1] + "4": {"Paired": ("b", 1)},  # a device that never said its name
            WATCH[:-1] + "5": {"Name": ("s", "Polar Scale 00000005"), "Paired": ("b", 1)},  # not a watch
        }
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.server.close()

    def _accept(self):
        try:
            while True:
                threading.Thread(target=self._serve, args=(self.server.accept()[0],), daemon=True).start()
        except OSError:
            pass  # closed

    def _serve(self, connection):
        with connection, connection.makefile("rb") as stream:
            assert stream.read(1) == b"\0"
            uid = str(os.getuid()).encode().hex()
            assert stream.readline() == f"AUTH EXTERNAL {uid}\r\n".encode()
            connection.sendall(b"OK 0123456789abcdef\r\n")
            assert stream.readline() == b"NEGOTIATE_UNIX_FD\r\n"
            connection.sendall(b"AGREE_UNIX_FD\r\n")
            assert stream.readline() == b"BEGIN\r\n"
            while head := stream.read(16):
                body, serial, fields = struct.unpack("<III", head[4:])
                rest = stream.read(fields + -fields % 8 + body)
                found = dict(bluetooth._Reader(head + rest, 12)._value("a(yv)")[0])
                member = found[bluetooth.MEMBER]
                self.calls.append(member)
                values = bluetooth._Reader(rest[fields + -fields % 8 :]).values(found.get(bluetooth.SIGNATURE, ""))
                # A signal in the middle, as the bus sends after Hello.
                self._send(connection, 4, 0, "s", [":1.1"])
                if self.watch.gone and self.reason:
                    fields = [(bluetooth.INTERFACE, ("s", bluetooth.DEVICE)), (bluetooth.MEMBER, ("s", "Disconnected"))]
                    self._send(connection, 4, 0, "ss", ["org.bluez.Reason.Remote", self.reason], more=fields)
                reply = self._answer(found[bluetooth.PATH], member, values)
                self._send(connection, 3 if reply[0] == "error" else 2, serial, *reply[-2 - (len(reply) == 3) :])

    def _send(self, connection, kind, serial, signature, values, sockets=(), more=()):
        if signature == "error":
            signature = "s"
        body = b""
        for one, value in zip(parts(signature), values, strict=True):
            body = pack(one, value, body)
        fields = [(5, ("u", serial)), (8, ("g", signature)), (9, ("u", len(sockets))), *more]
        head = pack("a(yv)", fields, struct.pack("<cBBBII", b"l", kind, 0, 1, len(body), 99))
        message = head + bytes(-len(head) % 8) + body
        if sockets:
            socket.send_fds(connection, [message], [s.fileno() for s in sockets])
            for s in sockets:
                s.close()
        else:
            connection.sendall(message)

    def _answer(self, path, member, values):
        if member == "Hello":
            return "s", [":1.1"]
        if member == "GetManagedObjects":
            objects = {p: {bluetooth.DEVICE: d} for p, d in self.devices.items()}
            if self.files and self.connected:
                for i, uuid in enumerate((bluetooth.REQUESTS, bluetooth.NOTIFICATIONS, bluetooth.TO_WATCH)):
                    # The same service of another watch must not be taken for ours.
                    for p in (WATCH, WATCH[:-1] + "2"):
                        objects[f"{p}/service0001/char000{i}"] = {bluetooth.CHARACTERISTIC: {"UUID": ("s", uuid)}}
            return "a{oa{sa{sv}}}", [objects]
        if member == "AddMatch":
            assert WATCH in values[0]
            return "", []
        if member == "Get":
            return "v", [("b", int(self.connected))]
        assert path.startswith(WATCH), path
        if member == "Connect":
            if self.unreachable:
                return "error", ["le-connection-abort-by-local"]
            self.connected = True
            return "", []
        if member == "Disconnect":
            self.connected = False
            return "", []
        if member == "StartNotify":
            assert path.endswith("char0001")
            return "", []
        if member == "WriteValue":
            assert path.endswith("char0002") and values[1] == {}
            if self.watch.gone:
                return "error", ["Not connected"]
            assert not self.watch.closed, "told after the sockets were closed"
            self.told.append(bytes(values[0]))
            return "", []
        assert path.endswith("char0000") and values == [{}]
        if member == "AcquireNotify":
            incoming, self.outgoing = self.watch.connect()
            return "hq", [0, self.watch.mtu], [incoming]
        assert member == "AcquireWrite", member
        return "hq", [0, self.watch.mtu], [self.outgoing]


@unittest.skipUnless(sys.platform == "linux", "Bluetooth is for Linux only")
class Base(unittest.TestCase):
    def setUp(self):
        i18n.use("en")
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def connect(self, files=None, mtu=LARGE, timeout=5.0):
        """The simulated watch, and a Watch on it without BlueZ."""
        fake = FakeBleWatch(files, mtu)
        self.addCleanup(fake.close)
        link = bluetooth._BleLink(*fake.connect(), mtu, timeout)
        with mock.patch.object(bluetooth, "open_link", return_value=link):
            watch = Watch("", bluetooth=True)
        self.addCleanup(watch.close)
        return fake, watch


class PacketTest(Base):
    def test_a_long_file_in_small_and_large_packets(self):
        content = bytes(range(256)) * 9  # more than 16 packets: their number starts again from 0
        path = "/U/0/20260301/E/100000/00/SAMPLES.GZB"
        for mtu in (SMALL, LARGE):
            with self.subTest(mtu=mtu):
                fake, watch = self.connect({path: content, "/EMPTY.BPB": b""}, mtu)
                self.assertEqual(watch.read(path), content)
                self.assertEqual(fake.received, 3 if mtu == SMALL else 1)
                self.assertEqual(watch.read("/EMPTY.BPB"), b"")

    def test_only_reads_leave_the_computer(self):
        fake, watch = self.connect()
        path = "/U/0/S/PREFS.BPB"
        twice = wire.serialize([wire.uint(1, 0), wire.uint(1, 3), wire.text(2, path)])
        for name, attempt in {
            "write": lambda: watch.write(path, b"x"),
            "new folder": lambda: watch.write("/U/0/NEW/", b""),
            "remove": lambda: watch.remove(path),
            "set the time": lambda: watch.query(1),
            "announce a sync": lambda: watch.query(13),
            "a read, then a removal": lambda: watch._link.exchange(len(twice).to_bytes(2, "little") + twice),
            "nothing": lambda: watch._link.exchange(b"\0\0"),
        }.items():
            with self.subTest(name), self.assertRaisesRegex(DeviceError, "only reads"):
                attempt()
        watch.read(path)  # the watch answers this one, so it has seen all that was sent before
        self.assertEqual((fake.received, fake.reads), (1, [path]))

    def test_a_refusal_has_its_code(self):
        _, watch = self.connect()
        with self.assertRaises(StatusError) as caught:
            watch.read("/NOTHING.BPB")
        self.assertEqual(caught.exception.code, 103)

    def test_a_lost_packet_never_makes_a_file(self):
        path = "/U/0/20260301/A.BPB"
        for lost in (0, 1):
            with self.subTest(lost=lost):
                fake, watch = self.connect({path: b"x" * 1000})
                fake.lose = lost
                with self.assertRaisesRegex(DeviceError, "at position"):
                    watch.read(path)
                self.assertEqual(fake.reads, [path] * 3)

    def test_a_file_with_a_lost_packet_is_read_again(self):
        path, other = "/U/0/20260301/A.BPB", "/U/0/20260301/B.BPB"
        fake, watch = self.connect({path: b"x" * 9000, other: b"y" * 9000})
        fake.lose, fake.losses = 12, 2
        self.assertEqual(watch.read(path), b"x" * 9000)
        self.assertEqual(watch.read(other), b"y" * 9000)  # and not the end of the first one
        self.assertEqual(fake.reads, [path] * 3 + [other])

    def test_a_lost_last_packet_stops_the_copy(self):
        path = "/U/0/20260301/A.BPB"
        fake, watch = self.connect({path: b"x" * 500}, timeout=0.1)
        fake.lose = 2
        with self.assertRaisesRegex(DeviceError, "timeout"):
            watch.read(path)
        self.assertEqual(fake.reads, [path])

    def test_a_silent_watch(self):
        fake, watch = self.connect(timeout=0.1)
        fake.lose = 0
        with self.assertRaisesRegex(DeviceError, "timeout"):
            watch.read("/U/0/S/")


class QuickCopyTest(Base):
    """The copy that does not look again at the days that are over."""

    def setUp(self):
        super().setUp()
        self.root = self.dir / "copy"
        today = date.today()
        self.days = [f"{today - timedelta(days=n):%Y%m%d}" for n in range(9, -1, -1)]
        self.fake, self.watch = self.connect({self.file(day): b"abc" for day in self.days})

    def file(self, day):
        return f"/U/0/{day}/ACT/A.BPB"

    def looked_at(self, **options):
        self.fake.lists.clear()
        pull(self.watch, self.root, **options)
        return [day for day in self.days if f"/U/0/{day}/" in self.fake.lists]

    def test_the_first_copy_takes_everything_and_the_next_only_the_end(self):
        self.assertEqual(self.looked_at(quick=True), self.days)
        self.assertEqual(self.looked_at(quick=True), self.days[-3:])
        self.assertEqual(self.looked_at(), self.days)
        self.assertEqual(self.looked_at(quick=True, everything=True), self.days)

    def test_the_last_day_of_the_previous_copy_is_completed(self):
        # The copy of a day in progress, then ten days without a copy.
        early, late = self.days[4], self.days[5:]
        for day in late:
            del self.fake.files[self.file(day)]
        pull(self.watch, self.root, quick=True)
        self.fake.files |= {self.file(day): b"abc" for day in late}
        self.fake.files[f"/U/0/{early}/E/200000/TSESS.BPB"] = b"a session of that evening"
        self.assertEqual(self.looked_at(quick=True), self.days[2:])
        self.assertTrue((self.root / f"U/0/{early}/E/200000/TSESS.BPB").exists())

    def test_an_interrupted_or_refused_copy_is_not_taken_for_complete(self):
        self.fake.leave_after = 12
        with self.assertRaises(DeviceError):
            pull(self.watch, self.root, quick=True)
        self.assertFalse((self.root / SETTLED_FILE).exists())
        self.fake, self.watch = self.connect(self.fake.files)
        self.fake.refuse = {self.file(self.days[6]): 106}  # not copied yet
        self.assertEqual(self.looked_at(quick=True), self.days)
        self.assertEqual(self.looked_at(quick=True), self.days)
        self.fake.refuse = {}
        self.assertEqual(self.looked_at(quick=True), self.days)
        self.assertEqual(self.looked_at(quick=True), self.days[-3:])

    def test_a_day_missing_on_the_computer_is_copied_again(self):
        pull(self.watch, self.root)
        (self.root / self.file(self.days[1])[1:]).unlink()
        (self.root / f"U/0/{self.days[1]}/ACT").rmdir()
        (self.root / f"U/0/{self.days[1]}").rmdir()
        self.assertEqual(self.looked_at(quick=True), [self.days[1], *self.days[-3:]])

    def test_a_damaged_note_only_makes_the_copy_longer(self):
        for content in (b"", b"[]", b'{"before": 3}', b'{"before": "tomorrow"}', b"\xff"):
            with self.subTest(content):
                pull(self.watch, self.root)
                (self.root / SETTLED_FILE).write_bytes(content)
                self.assertEqual(self.looked_at(quick=True), self.days)

    def test_days_of_another_century_do_not_settle_today(self):
        self.fake.files |= {self.file(day): b"abc" for day in ("21000101", "21000102", "21000103")}
        pull(self.watch, self.root)
        self.assertEqual(json.loads((self.root / SETTLED_FILE).read_text()), {"before": self.days[-3]})

    def test_a_large_file_is_read_again_only_when_it_grows(self):
        large, small = "/U/0/AUTOS/AUTOS000.BPB", "/U/0/S/PREFS.BPB"
        self.fake.files[large] = b"x" * 5000
        pull(self.watch, self.root, quick=True)

        def read_again(**options):
            self.fake.reads.clear()
            pull(self.watch, self.root, **options)
            return [path for path in (large, small) if path in self.fake.reads]

        self.assertEqual(read_again(quick=True), [small])
        self.assertEqual(read_again(), [large, small])
        self.assertEqual(read_again(quick=True, everything=True), [large, small])
        self.fake.files[large] += b"y"
        self.assertEqual(read_again(quick=True), [large, small])
        self.assertEqual((self.root / large[1:]).stat().st_size, 5001)


class CommandTest(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeBleWatch({"/U/0/20260301/ACT/A.BPB": b"abc" * 200})
        self.addCleanup(self.fake.close)
        self.bluez = FakeBluez(str(self.dir / "bus"), self.fake)
        self.addCleanup(self.bluez.close)
        self.enterContext(mock.patch.object(bluetooth, "SYSTEM_BUS", str(self.dir / "bus")))

    def sync(self, *before):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--lang", "en", "--dir", str(self.dir / "data"), *before, "sync", "--bluetooth"])
        return code, out.getvalue(), err.getvalue()

    def test_the_copy_goes_where_the_cable_puts_it(self):
        self.assertEqual(bluetooth.find_ports(), [Port(WATCH, "Polar Grit X Pro", SERIAL, bluetooth=True)])
        code, out, err = self.sync()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("4 files copied", out)
        copied = self.dir / "data" / SERIAL / "U/0/20260301/ACT/A.BPB"
        self.assertEqual(copied.read_bytes(), b"abc" * 200)
        self.assertEqual(self.fake.queries, [ASK])  # the clock is not set
        self.assertEqual(self.bluez.told, BEGIN + END)
        self.assertEqual(self.fake.put_count, 0)
        self.assertEqual(self.bluez.calls.count("Disconnect"), 1)
        self.assertIn("0 files copied", self.sync()[1])

    def test_a_connection_that_was_there_stays(self):
        self.bluez.connected = True
        self.assertEqual(self.sync()[0], 0)
        self.assertNotIn("Connect", self.bluez.calls)
        self.assertNotIn("Disconnect", self.bluez.calls)

    def test_a_watch_that_refuses_a_sync_is_told_nothing(self):
        self.fake.refuse = {ASK: 202}
        code, _, err = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("busy", err)
        self.assertEqual(self.bluez.told, [])
        self.assertFalse(self.bluez.connected)

    def test_a_sync_that_stops_early_is_ended_as_not_completed(self):
        for error, expected in ((KeyboardInterrupt(), 130), (DeviceError("a reason"), 1)):
            with self.subTest(expected), mock.patch.object(cli, "pull", side_effect=error):
                self.bluez.told.clear()
                self.assertEqual(self.sync()[0], expected)
                self.assertEqual(self.bluez.told, BEGIN + STOPPED)
                self.assertFalse(self.bluez.connected)

    def test_an_end_that_the_watch_did_not_get_is_said(self):
        def pull_then_leave(*args, **options):
            report = pull(*args, **options)
            self.fake.gone = True
            return report

        with mock.patch.object(cli, "pull", pull_then_leave):
            code, out, err = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("4 files copied", out)
        self.assertRegex(err, "files are copied, but .*Not connected")
        self.assertEqual(self.bluez.told, BEGIN)
        self.assertFalse(self.bluez.connected)

    def test_no_message_can_reset_the_watch(self):
        # 2 is the reset. Each message is one packet: its number is the second byte.
        source = Path(bluetooth.__file__).read_text()
        self.assertEqual(source.count('"WriteValue"'), 1)
        names = re.findall(r"\btell\((\w+)\)", source)
        self.assertEqual(source.count("tell("), len(names) + 1)  # and its definition
        self.assertEqual([getattr(bluetooth, name) for name in names], [END[0], STOPPED[0], END[1], *BEGIN])
        self.assertNotIn(2, [message[1] for message in BEGIN + END + STOPPED])

    def test_failures_are_explained_and_leave_nothing_open(self):
        def unpaired():
            self.bluez.devices[WATCH]["Paired"] = ("b", 0)

        def leaves_without_a_word():
            self.bluez.reason, self.fake.leave_after = None, 3

        for name, change, text in (
            ("out of reach", lambda: setattr(self.bluez, "unreachable", True), "is it near.*le-connection-abort"),
            ("no file service", lambda: setattr(self.bluez, "files", False), "use the USB cable"),
            ("leaves in the middle", lambda: setattr(self.fake, "leave_after", 3), "lost .*remote user.* are kept"),
            ("leaves, with an older BlueZ", leaves_without_a_word, "lost .unknown error"),
            ("not paired", unpaired, "pair it first"),
            ("no Bluetooth", self.bluez.close, "Bluetooth"),
        ):
            with self.subTest(name):
                self.bluez.calls.clear()
                change()
                if name == "no Bluetooth":
                    (self.dir / "bus").unlink()
                code, _, err = self.sync()
                self.assertEqual(code, 1)
                self.assertRegex(err, text)
                self.assertEqual(self.bluez.calls.count("Connect"), self.bluez.calls.count("Disconnect"))
                self.assertFalse(self.bluez.connected)
                self.bluez.unreachable, self.bluez.files, self.fake.leave_after = False, True, None
                self.fake.gone = False

    def test_several_watches_need_a_choice(self):
        self.bluez.devices[WATCH[:-1] + "2"]["Paired"] = ("b", 1)
        code, _, err = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("00000002 (Polar Vantage V3)", err)
        self.assertEqual(self.sync("--device", SERIAL)[0], 0)


class PlatformTest(unittest.TestCase):
    def test_other_systems_say_so(self):
        i18n.use("en")
        with mock.patch.object(sys, "platform", "darwin"), self.assertRaisesRegex(DeviceError, "Linux only"):
            bluetooth.find_ports()


if __name__ == "__main__":
    unittest.main()
