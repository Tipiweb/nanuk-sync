"""Tests for scale.py, on the simulated BlueZ of test_bluetooth.py. The weights are invented."""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from test_bluetooth import FakeBluez

from nanuk_sync import bluetooth, i18n, scale
from nanuk_sync.device import DeviceError

SCALE = "/org/bluez/hci0/dev_00_00_00_00_00_09"
SOURCE = SCALE + "/service0017/char001a"


class FakeScale(FakeBluez):
    """BlueZ with a scale. Each connection takes the next item of `visits`.

    None: nobody is on it, BlueZ gives up. bytes: a measurement. A list: several.
    """

    def __init__(self, path, visits=()):
        self.visits = list(visits)
        self.name, self.paired, self.powered = "Polar Scale 00000000", 1, 1
        self.refusals = 0  # StartNotify calls refused before one is accepted
        self.early = False  # say the weight before the subscription is answered
        self.asleep = threading.Event()  # when set, a connection is never answered
        super().__init__(path, SimpleNamespace(gone=False))

    def _changed(self, connection, path, interface, name, value):
        more = [(1, ("o", path)), (2, ("s", scale.PROPERTIES)), (3, ("s", "PropertiesChanged"))]
        self._send(connection, 4, 0, "sa{sv}as", [interface, {name: value}, []], more=more)

    def _send(self, connection, kind, serial, signature, values, sockets=(), more=()):
        if signature == "silence":
            return
        after = None
        if signature == "weights":
            signature, values, after = "", [], values
            if self.early:
                self._weigh(connection, after)
        super()._send(connection, kind, serial, signature, values, sockets, more)
        if after is not None:
            if not self.early:
                self._weigh(connection, after)
            self._changed(connection, SCALE, bluetooth.DEVICE, "Connected", ("b", 0))

    def _weigh(self, connection, measurements):
        self._changed(
            connection, SCALE + "/service0001/char0002", scale.CHARACTERISTIC, "Value", ("ay", b"\x00\x01\x02")
        )
        for raw in measurements:
            self._changed(connection, SOURCE, scale.CHARACTERISTIC, "Value", ("ay", raw))

    def _answer(self, path, member, values):
        if member == "Hello":
            return "s", [":1.1"]
        if member == "GetManagedObjects":
            device = {"Name": ("s", self.name), "Paired": ("b", self.paired)}
            objects = {
                "/org/bluez/hci0": {scale.ADAPTER: {"Powered": ("b", self.powered)}},
                SCALE: {scale.DEVICE: device},
                SOURCE: {scale.CHARACTERISTIC: {"UUID": ("s", scale.MEASUREMENT)}},
                SCALE[:-1] + "8/service0017/char001a": {scale.CHARACTERISTIC: {"UUID": ("s", scale.MEASUREMENT)}},
            }
            return "a{oa{sa{sv}}}", [objects]
        if member == "AddMatch":
            assert SCALE in values[0]
            return "", []
        assert path.startswith(SCALE), path
        if member == "Connect":
            if self.asleep.is_set():
                return "silence", []
            visit = self.visits.pop(0) if self.visits else None
            if visit is None:
                return "error", ["le-connection-abort-by-local"]
            self.said = visit if isinstance(visit, list) else [visit]
            return "", []
        if member == "StartNotify":
            assert path == SOURCE
            if self.refusals:
                self.refusals -= 1
                return "error", ["Not connected"]
            return "weights", self.said
        assert member == "Disconnect", member
        return "", []


@unittest.skipUnless(sys.platform == "linux", "Bluetooth is for Linux only")
class ScaleTest(unittest.TestCase):
    def setUp(self):
        i18n.use("en")
        self.path = str(Path(self.enterContext(tempfile.TemporaryDirectory())) / "bus")
        self.enterContext(mock.patch.object(bluetooth, "SYSTEM_BUS", self.path))
        self.enterContext(mock.patch.object(scale, "POLL", 0.01))

    def scale(self, *visits):
        fake = FakeScale(self.path, visits)
        self.addCleanup(fake.close)
        return fake

    def test_a_weight(self):
        fake = self.scale(b"\x00\xbc\x02")
        self.assertTrue(scale.paired())
        self.assertEqual(scale.weigh(5), 70.0)
        self.assertEqual(fake.calls.count("Disconnect"), 1)

    def test_nobody_at_first(self):
        fake = self.scale(None, None, b"\x00\xbd\x02")
        self.assertEqual(scale.weigh(5), 70.1)
        self.assertEqual(fake.calls.count("Connect"), 3)

    def test_a_weight_said_before_the_subscription_is_answered(self):
        self.scale(b"\x00\xbc\x02").early = True
        self.assertEqual(scale.weigh(5), 70.0)

    def test_services_that_take_a_moment(self):
        self.scale(b"\x00\xbc\x02").refusals = 3
        self.assertEqual(scale.weigh(5), 70.0)

    def test_a_failed_measurement_is_not_a_weight(self):
        self.scale([b"\x00\xff\xff", b"\x00", b"\x00\x00\x00"], [b"\x00\xff\xff", b"\x00\xbc\x02"])
        self.assertEqual(scale.weigh(5), 70.0)

    def test_nobody_comes(self):
        fake = self.scale()
        self.assertIsNone(scale.weigh(0.1))
        self.assertEqual(fake.calls[-1], "Disconnect")

    def test_the_wait_can_be_stopped_while_bluez_waits(self):
        fake = self.scale()
        fake.asleep.set()
        stop = threading.Event()
        threading.Timer(0.05, stop.set).start()
        start = time.monotonic()
        self.assertIsNone(scale.weigh(30, stop.is_set))
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(fake.calls[-1], "Disconnect")  # BlueZ no longer waits for the scale

    def test_what_cannot_work_is_said_at_once(self):
        fake = self.scale(b"\x01\xbc\x02")
        with self.assertRaisesRegex(DeviceError, "pounds"):
            scale.weigh(5)
        fake.powered = 0
        with self.assertRaisesRegex(DeviceError, "off"):
            scale.weigh(5)
        fake.powered, fake.paired = 1, 0
        self.assertFalse(scale.paired())
        with self.assertRaisesRegex(DeviceError, "paired"):
            scale.weigh(5)
        fake.paired, fake.name = 1, "Another Scale"
        self.assertFalse(scale.paired())

    def test_no_bluetooth(self):
        self.assertFalse(scale.paired())
        with self.assertRaises(DeviceError):
            scale.weigh(1)


class PlatformTest(unittest.TestCase):
    def test_other_systems_say_so(self):
        i18n.use("en")
        with mock.patch.object(scale.sys, "platform", "darwin"):
            self.assertFalse(scale.paired())
            with self.assertRaisesRegex(DeviceError, "Linux"):
                scale.weigh(1)


if __name__ == "__main__":
    unittest.main()
