"""A simulated watch behind a pseudo-terminal, and builders for its files."""

import gzip
import os
import struct
import threading
import tty

from nanuk_sync import wire
from nanuk_sync.device import GET, MAX_PAYLOAD, PUT, REMOVE


def date(y, m, d):
    return [wire.uint(1, y), wire.uint(2, m), wire.uint(3, d)]


def clock(h, m, s=0, ms=0):
    return [wire.uint(1, h), wire.uint(2, m), wire.uint(3, s), wire.uint(4, ms)]


def local(y, mo, d, h, mi, s=0, offset=60):
    return [wire.message(1, date(y, mo, d)), wire.message(2, clock(h, mi, s)), wire.uint(3, 0), wire.uint(4, offset)]


def packed(number, values, fmt=None):
    if fmt:
        return wire.Field(number, wire.BYTES, b"".join(struct.pack(fmt, v) for v in values))
    return wire.Field(number, wire.BYTES, b"".join(wire.write_varint(v) for v in values))


def device_settings():
    return wire.serialize(
        [
            wire.message(1, [wire.uint(4, 1), wire.uint(11, 2), wire.uint(99, 7)]),
            wire.message(2, [wire.uint(1, 3), wire.message(2, clock(6, 0))]),
            wire.message(20, [wire.uint(1, 0)]),
            wire.text(77, "unknown field"),
            wire.message(101, local(2026, 1, 1, 0, 0)[:2] + [wire.uint(3, 0)]),
        ]
    )


def preferences():
    return wire.serialize(
        [
            wire.message(1, [wire.message(1, [wire.text(1, "fr")]), wire.uint(2, 1)]),
            wire.message(101, local(2026, 1, 1, 0, 0)[:2] + [wire.uint(3, 0)]),
        ]
    )


def physical():
    stamp = wire.message(2, local(2026, 1, 1, 0, 0)[:2] + [wire.uint(3, 0)])
    return wire.serialize(
        [
            wire.message(3, [wire.float32(1, 70.0), stamp, wire.uint(3, 0)]),
            wire.message(17, [wire.uint(1, 480), stamp]),
            wire.text(50, "x" * 700),  # longer than one frame
            wire.message(100, local(2026, 1, 1, 0, 0)[:2] + [wire.uint(3, 0)]),
        ]
    )


def session_files(prefix="/U/0/20260301/E/100000/"):
    """Four seconds of running with a ten second pause after the second one."""
    start = local(2026, 3, 1, 10, 0)
    pause = wire.message(30, [wire.message(1, clock(0, 0, 1, 500)), wire.message(2, clock(0, 0, 10))])
    samples = [
        wire.message(1, [wire.uint(3, 1)]),
        packed(2, [100, 0, 120, 130]),
        packed(6, [10.0, 11.0], "<f"),
        packed(6, [12.0, 13.0], "<f"),
        wire.message(7, [wire.uint(1, 0), wire.float32(2, 5.0), wire.uint(3, 2)]),
        wire.message(7, [wire.uint(1, 2), wire.float32(2, 100.0), wire.uint(3, 2)]),
        packed(9, [3.6, 7.2, 7.2, 7.2], "<f"),
        wire.message(10, [wire.uint(1, 3), wire.uint(2, 3)]),
        pause,
    ]
    route = [packed(1, [1000, 3000]), packed(2, [47.5, 47.6], "<d"), packed(3, [-5.0, -5.1], "<d"), packed(4, [20, 22])]
    name = wire.message(3, [wire.message(1, [wire.text(1, "en")]), wire.message(2, [wire.text(1, "Run & fun")])])
    return {
        prefix + "TSESS.BPB": wire.serialize(
            [
                wire.message(1, start),
                wire.uint(2, 1),
                wire.message(5, clock(0, 0, 4)),
                wire.float32(6, 8.0),
                wire.uint(7, 3),
                wire.message(8, [wire.uint(1, 117), wire.uint(2, 130)]),
            ]
        ),
        prefix + "00/BASE.BPB": wire.serialize(
            [
                wire.message(1, start),
                wire.message(2, clock(0, 0, 4)),
                wire.message(3, [wire.uint(1, 1)]),
                wire.float32(4, 8.0),
                wire.uint(5, 3),
            ]
        ),
        prefix + "00/SPORT.BPB": wire.serialize([wire.message(1, [wire.uint(1, 1)]), name]),
        prefix + "00/SAMPLES.GZB": gzip.compress(wire.serialize(samples)),
        prefix + "00/ROUTE.GZB": gzip.compress(wire.serialize(route)),
    }


DISK = wire.serialize([wire.uint(1, 512), wire.uint(2, 25000), wire.uint(3, 10000)])


class FakeWatch:
    """Speaks the frame protocol on a pseudo-terminal, from a dict of files."""

    def __init__(self, files=None):
        self.files = {
            "/U/0/S/UDEVSET.BPB": device_settings(),
            "/U/0/S/PREFS.BPB": preferences(),
            "/U/0/S/PHYSDATA.BPB": physical(),
            **(files or {}),
        }
        self.queries = []
        self.reads = []
        self.corrupt_next_write = False
        self.put_count = 0
        self.disconnect_on_put = 0  # unplug instead of answering the request after this many PUTs; 0 = never
        self.disconnect_on_next = False
        self.deaf_after_put = False  # do not answer the read that follows a PUT
        self.deaf_next_get = False
        self.clock = wire.serialize([wire.message(1, date(2020, 1, 1)), wire.message(2, clock(0, 0)), wire.uint(3, 0)])
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        self.path = os.ttyname(self.slave)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def close(self):
        for fd in (self.slave, self.master):
            try:
                os.close(fd)
            except OSError:
                pass  # already closed, for example by a simulated disconnection
        self.thread.join(2)

    def _take(self, size):
        data = b""
        while len(data) < size:
            chunk = os.read(self.master, size - len(data))
            if not chunk:
                raise OSError("closed")  # macOS returns nothing here, where Linux raises EIO
            data += chunk
        return data

    def _frame(self):
        flags, *length = self._take(3)
        return flags, self._take(int.from_bytes(bytes(length), "little"))

    def _put(self, flags, payload):
        os.write(self.master, bytes([flags]) + len(payload).to_bytes(2, "little") + payload)

    def _status(self, code):
        self._put(1, code.to_bytes(2, "little"))

    def _run(self):
        try:
            while True:
                flags, message = self._frame()
                first = True
                while flags & 8:
                    self._put(9 if first else 8, b"")
                    first = False
                    flags, more = self._frame()
                    message += more
                self._answer(message)
        except OSError:
            pass  # the terminal was closed

    def _reply(self, data):
        self._put(7, b"\x03\x08\x32")  # a battery notification in the middle
        chunks = [data[i : i + MAX_PAYLOAD] for i in range(0, len(data), MAX_PAYLOAD)] or [b""]
        for i, chunk in enumerate(chunks):
            last = i == len(chunks) - 1
            self._put(4 | (0 if i else 1) | (0 if last else 8), chunk)
            if not last:
                assert self._frame() == (8, b"")

    def _answer(self, message):
        if self.disconnect_on_next:
            # The request was read, but the watch is unplugged instead of answering.
            os.close(self.master)
            return
        head = int.from_bytes(message[:2], "little")
        if head & 0x8000:
            query = head & 0x7FFF
            self.queries.append(query)
            if query == 3:
                self.clock = message[2:]
            answers = {4: self.clock, 5: DISK, 8: wire.serialize([wire.uint(1, 80)])}
            self._reply(answers.get(query, b""))
            return
        operation = {f.number: f.value for f in wire.parse(message[2 : 2 + head])}
        command, path, content = operation[1], operation[2].decode(), message[2 + head :]
        if command == GET and path.endswith("/"):
            sizes = {}
            for name, data in self.files.items():
                if name.startswith(path):
                    child, slash, _ = name[len(path) :].partition("/")
                    sizes[child + slash] = 0 if slash else len(data)
            if not sizes and path != "/":
                self._status(103)
                return
            entries = [wire.message(1, [wire.text(1, n), wire.uint(2, s)]) for n, s in sizes.items()]
            self._reply(wire.serialize(entries))
        elif path not in self.files:
            self._status(106 if command == PUT else 103)
        elif command == GET:
            if self.deaf_next_get:
                self.deaf_next_get = False
                return  # no answer: the watch has stopped answering
            self.reads.append(path)
            self._reply(self.files[path])
        else:
            self.files[path] = content[:-1] if self.corrupt_next_write else content
            self.corrupt_next_write = False
            self._reply(b"")
            if command == PUT:
                self.put_count += 1
                if self.disconnect_on_put and self.put_count >= self.disconnect_on_put:
                    self.disconnect_on_next = True  # unplugged before the next answer
                elif self.deaf_after_put:
                    self.deaf_after_put = False
                    self.deaf_next_get = True


class FakeLoop(FakeWatch):
    """The same files behind the 64-byte packets of older devices."""

    busy = 0  # number of requests to refuse

    def _run(self):
        try:
            while True:
                message, number, more = b"", 0, True
                while more:
                    packet = self._take(64)
                    assert packet[0] == 1 and packet[2] == number & 0xFF
                    more = packet[1] & 1
                    message += packet[3 : 2 + (packet[1] >> 2)]
                    if more:
                        self._send(b"", 1, number & 0xFF)
                    number += 1
                assert message[-1:] == b"\0"
                if self.busy:
                    self.busy -= 1
                    self._status(208)
                else:
                    self._answer(message[:-1])
        except OSError:
            pass

    def _send(self, payload, flags, number):
        packet = bytes([0x11, len(payload) + 1 << 2 | flags, number]) + payload
        os.write(self.master, packet.ljust(64, b"\0"))

    def _status(self, code):
        self._send(code.to_bytes(2, "little") + b"\0", 0, 0)

    def _reply(self, data):
        self._send(b"\x03\x08\x32\0", 2, 0)
        data = b"\0\0" + data + b"\0"
        chunks = [data[i : i + 61] for i in range(0, len(data), 61)]
        for i, chunk in enumerate(chunks):
            more = i < len(chunks) - 1
            self._send(chunk, int(more), i & 0xFF)
            if more:
                assert self._take(64)[:3] == bytes([1, 5, i & 0xFF])


class RouteWatch(FakeWatch):
    """A fake watch that keeps folders like the real one.

    PUT on a path ending in / creates the folder, writing into a folder that
    does not exist fails with status 200, an existing file is not overwritten
    unless `overwrites` says so, and chosen writes or removals can be made to fail, before or after storing.
    """

    overwrites = False  # True for the settings, which are written over the old ones

    def __init__(self, files=None, folders=(), fail_writes=(), corrupt_writes=(), fail_removes=(), after_writes=()):
        super().__init__(files)
        self.folders = {"/"}
        for path in self.files:
            self._add_parents(path)
        for path in folders:
            self.folders.add(path)
            self._add_parents(path)
        self.fail_writes = set(fail_writes)
        self.corrupt_writes = set(corrupt_writes)
        self.fail_removes = set(fail_removes)
        self.after_writes = set(after_writes)
        self.writes = []

    @staticmethod
    def _parent(path):
        return path.rstrip("/").rsplit("/", 1)[0] + "/"

    def _add_parents(self, path):
        parent = self._parent(path)
        while parent not in self.folders:
            self.folders.add(parent)
            parent = self._parent(parent)

    def _answer(self, message):
        head = int.from_bytes(message[:2], "little")
        if head & 0x8000:
            super()._answer(message)  # the queries, as before
            return
        operation = {f.number: f.value for f in wire.parse(message[2 : 2 + head])}
        command, path, content = operation[1], operation[2].decode(), message[2 + head :]
        if command == GET:
            if path.endswith("/"):
                self._list(path)
            elif path in self.files:
                self.reads.append(path)
                self._reply(self.files[path])
            else:
                self._status(103)
        elif command == PUT:
            self.writes.append(path)
            if path in self.fail_writes:
                self._status(200)
            elif path.endswith("/"):
                self._mkdir(path)
            else:
                self._write(path, content)
        elif command == REMOVE:
            self._remove(path)
        else:
            self._status(101)

    def _list(self, path):
        if path not in self.folders:
            self._status(103)
            return
        children = {}
        for name in self.folders:
            if name != path and self._parent(name) == path:
                children[name[len(path) :]] = 0
        for name, data in self.files.items():
            if self._parent(name) == path:
                children[name[len(path) :]] = len(data)
        entries = [wire.message(1, [wire.text(1, n), wire.uint(2, s)]) for n, s in sorted(children.items())]
        self._reply(wire.serialize(entries))

    def _mkdir(self, path):
        if path in self.folders:
            self._status(104)
        elif self._parent(path) not in self.folders:
            self._status(200)  # writing into a folder that does not exist
        else:
            self.folders.add(path)
            if path in self.after_writes:
                self._status(200)  # created, but the watch reports a failure
            else:
                self._reply(b"")

    def _write(self, path, content):
        if path in self.files and not self.overwrites:
            self._status(105)
        elif self._parent(path) not in self.folders:
            self._status(200)
        else:
            self.files[path] = b"corrupted" if path in self.corrupt_writes else content
            if path in self.after_writes:
                self._status(200)  # stored, but the watch reports a failure
            else:
                self._reply(b"")

    def _remove(self, path):
        if path in self.fail_removes:
            self._status(200)
        elif path.endswith("/"):
            if path not in self.folders:
                self._status(103)
            elif any(self._parent(n) == path for n in (*self.folders, *self.files)):
                self._status(200)  # not empty
            else:
                self.folders.discard(path)
                self._reply(b"")
        elif path in self.files:
            del self.files[path]
            self._reply(b"")
        else:
            self._status(103)
