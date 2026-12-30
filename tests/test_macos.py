"""Tests for the macOS support: an invented ioreg plist, port choice, folders,
and the HID packets through a fake IOKit layer.

No real Mac and no real device are involved: the ioreg output is invented,
and the IOKit and CoreFoundation functions are replaced by Python fakes that
bridge to a simulated watch on a pseudo-terminal.
"""

import ctypes
import os
import plistlib
import select
import subprocess
import sys
import tempfile
import termios
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from fake import FakeLoop, FakeWatch

from nanuk_sync import cli, device, i18n, macos, settings
from nanuk_sync.device import DeviceError, Port, StatusError, Watch

LOCATION = 0x14100000
HID_PATH = f"0x{LOCATION:x}"


def invented_plist() -> bytes:
    """An invented ioreg plist: two Polar watches, another vendor, no real data."""
    callout = {"IOClass": "IOCalloutDevice", "IOCalloutDevice": "/dev/cu.usbmodem1234501"}
    interface = {"IOClass": "IOUSBHostInterface", "IOChildServices": [callout]}
    watch = {
        "IOClass": "IOUSBHostDevice",
        "idVendor": 0x0DA4,
        "idProduct": 0x0014,
        "USB Product Name": "Invented Watch",
        "USB Serial Number": "INVENTED001",
        "IOChildServices": [interface],
    }
    other = {
        "idVendor": 0x1234,
        "USB Product Name": "Other vendor",
        "USB Serial Number": "OTHER0001",
        "IOChildServices": [{"IOCalloutDevice": "/dev/cu.usbmodem9999901"}],
    }
    no_port = {"idVendor": 0x0DA4, "USB Product Name": "No port", "USB Serial Number": "INVENTED003"}
    string_vendor = {
        "idVendor": "0x0da4",
        "USB Product Name": "String Vendor",
        "IOCalloutDevice": "/dev/cu.usbmodem7777701",
    }
    return plistlib.dumps([watch, other, no_port, string_vendor])


def fake_subprocess(run) -> types.SimpleNamespace:
    """A subprocess module whose run() is replaced, seen by macos.py only."""
    return types.SimpleNamespace(run=run, CalledProcessError=subprocess.CalledProcessError)


class PlistTest(unittest.TestCase):
    def test_parse_ioreg(self):
        ports = macos.parse_ioreg(invented_plist())
        self.assertEqual(
            [(p.path, p.product, p.serial, p.hid) for p in ports],
            [
                ("/dev/cu.usbmodem1234501", "Invented Watch", "INVENTED001", False),
                ("/dev/cu.usbmodem7777701", "String Vendor", "String Vendor", False),
            ],
        )

    def test_no_polar_watch(self):
        raw = plistlib.dumps([{"idVendor": 0x1234, "USB Product Name": "Other"}])
        self.assertEqual(macos.parse_ioreg(raw), [])

    def test_no_usb_device_prints_nothing(self):
        self.assertEqual(macos.parse_ioreg(b""), [])
        self.assertEqual(macos.parse_ioreg(b"\n  "), [])

    def test_broken_xml(self):
        with self.assertRaises(DeviceError):
            macos.parse_ioreg(b'<?xml version="1.0"?><plist><array>')

    def test_not_a_plist(self):
        with self.assertRaises(DeviceError):
            macos.parse_ioreg(b"this is not a plist")

    def test_same_device_listed_twice(self):
        callout = {"IOCalloutDevice": "/dev/cu.usbmodem1234501"}
        watch = {"idVendor": 0x0DA4, "USB Product Name": "Invented Watch", "IOChildServices": [callout]}
        hub = {"IOChildServices": [watch]}  # the same watch, listed again under a hub
        raw = plistlib.dumps([watch, hub])
        self.assertEqual([p.path for p in macos.parse_ioreg(raw)], ["/dev/cu.usbmodem1234501"])

    def test_ioreg_failure(self):
        def fail(command, **kwargs):
            raise OSError("no ioreg")

        with (
            mock.patch.object(macos, "subprocess", fake_subprocess(fail)),
            mock.patch.object(macos, "_hid_ports", return_value=[]),
            self.assertRaises(DeviceError),
        ):
            macos.find_ports()


class PortChoiceTest(unittest.TestCase):
    def setUp(self):
        i18n.use("en")

    def test_find_ports_dispatches_to_macos(self):
        ports = [Port("/dev/cu.usbmodem1234501", "Invented Watch", "INVENTED001")]
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(macos, "find_ports") as found:
            found.return_value = ports
            self.assertEqual(device.find_ports(), ports)

    def test_watch_dispatches_to_macos(self):
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(macos, "open_link") as opened:
            watch = Watch("/dev/cu.usbmodem1234501", hid=False, timeout=3)
            opened.assert_called_once_with("/dev/cu.usbmodem1234501", False, 3)
            watch.close()

    def test_choose_port(self):
        ports = [
            Port("/dev/cu.usbmodem1234501", "Invented Watch", "INVENTED001"),
            Port(HID_PATH, "Invented Loop", "INVENTED002", hid=True),
        ]
        with mock.patch.object(cli, "find_ports", return_value=ports):
            self.assertEqual(cli.choose_port("INVENTED002").path, HID_PATH)
            self.assertEqual(cli.choose_port("/dev/cu.usbmodem1234501").serial, "INVENTED001")
            with self.assertRaises(DeviceError):
                cli.choose_port()
            with self.assertRaises(DeviceError):
                cli.choose_port("INVENTED009")

    def test_open_link_transports(self):
        fake = FakeWatch({})
        self.addCleanup(fake.close)
        serial = macos.open_link(fake.path, False, 1)
        self.assertIsInstance(serial, macos.SerialLink)
        serial.close()
        hid = macos.open_link(fake.path, True, 1)
        self.assertIsInstance(hid, macos.FileHidLink)
        hid.close()

    def test_serial_watch_through_the_macos_dispatch(self):
        fake = FakeWatch({"/A.BIN": b"abc"})
        self.addCleanup(fake.close)
        with mock.patch.object(sys, "platform", "darwin"), Watch(fake.path, timeout=2) as watch:
            self.assertIsInstance(watch._link, macos.SerialLink)
            self.assertEqual(watch.read("/A.BIN"), b"abc")

    def test_port_is_not_opened_twice(self):
        fake = FakeWatch({})
        self.addCleanup(fake.close)
        first = macos.open_link(fake.path, False, 1)
        self.addCleanup(first.close)
        with self.assertRaises(DeviceError):
            macos.open_link(fake.path, False, 1)

    @unittest.skipUnless(hasattr(termios, "TIOCEXCL"), "no TIOCEXCL on this platform")
    def test_lock_falls_back_to_tiocexcl(self):
        class Dummy:
            _fd = 0

        with (
            mock.patch.object(macos.fcntl, "flock", side_effect=OSError("unsupported")),
            mock.patch.object(macos.fcntl, "ioctl") as ioctl,
        ):
            macos._MacFile._lock(Dummy())
        ioctl.assert_called_once_with(0, termios.TIOCEXCL)


class FolderTest(unittest.TestCase):
    def test_macos_folders(self):
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.dict(os.environ, {"HOME": home}, clear=True),
        ):
            support = Path(home) / "Library" / "Application Support"
            self.assertEqual(cli.default_dir(), support / "nanuk-sync")
            self.assertEqual(settings.backup_dir(), support / "nanuk-sync" / "backups")

    def test_xdg_variables_win_on_macos(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as xdg:
            env = {"HOME": home, "XDG_DATA_HOME": xdg, "XDG_STATE_HOME": xdg}
            with mock.patch.object(sys, "platform", "darwin"), mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(cli.default_dir(), Path(xdg) / "nanuk-sync")
                self.assertEqual(settings.backup_dir(), Path(xdg) / "nanuk-sync" / "backups")

    def test_linux_folders_are_unchanged(self):
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.dict(os.environ, {"HOME": home}, clear=True),
        ):
            self.assertEqual(cli.default_dir(), Path(home) / ".local" / "share" / "nanuk-sync")
            self.assertEqual(settings.backup_dir(), Path(home) / ".local" / "state" / "nanuk-sync" / "backups")


class LanguageTest(unittest.TestCase):
    def test_macos_languages_when_lang_is_not_set(self):
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(macos, "preferred_languages", return_value=["fr-FR", "en-US"]),
        ):
            self.assertEqual(i18n.system_language(), "fr")

    def test_preferred_languages_parses_defaults_output(self):
        output = '(\n    "fr-FR",\n    "en-US"\n)\n'
        done = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
        with mock.patch.object(macos, "subprocess", fake_subprocess(lambda *a, **k: done)):
            self.assertEqual(macos.preferred_languages(), ["fr-FR", "en-US"])

    def test_preferred_languages_failure(self):
        def fail(*args, **kwargs):
            raise OSError("no defaults")

        with mock.patch.object(macos, "subprocess", fake_subprocess(fail)):
            self.assertEqual(macos.preferred_languages(), [])

    def test_frameworks_only_on_macos(self):
        with mock.patch.object(sys, "platform", "linux"), self.assertRaises(DeviceError):
            macos._frameworks()


class FakeCF:
    """The CoreFoundation functions macos.py uses, as plain Python objects."""

    def __init__(self, iokit):
        self.iokit = iokit

    def CFRetain(self, ref):
        return ref

    def CFRelease(self, ref):
        pass

    def CFStringCreateWithCString(self, allocator, text, encoding):
        return text.decode()

    def CFStringGetLength(self, text):
        return len(text)

    def CFStringGetMaximumSizeForEncoding(self, length, encoding):
        return 4 * length + 4

    def CFStringGetCString(self, text, buffer, size, encoding):
        raw = text.encode()[: size - 1]
        ctypes.memmove(buffer, raw + b"\0", len(raw) + 1)
        return 1

    def CFSetGetCount(self, refs):
        return len(refs)

    def CFSetGetValues(self, refs, buffer):
        for index, ref in enumerate(refs):
            buffer[index] = ref

    def CFNumberGetValue(self, number, number_type, pointer):
        pointer.contents.value = number
        return 1

    def CFRunLoopGetCurrent(self):
        return 1

    def CFRunLoopRunInMode(self, mode, seconds, return_after_source):
        return self.iokit.deliver(seconds)


class FakeIOKit:
    """The IOKit functions macos.py uses, bridged to a FakeLoop on a pty.

    IOHIDManagerScheduleWithRunLoop is left out on purpose: the real process
    crashes when a scheduled manager is released.

    Output reports are written to the terminal as they are, byte 0 being the
    report id; input reports are read from it and handed to the registered
    callback when the run loop runs, id included.
    """

    def __init__(self, loop, product="Invented Loop", serial="INVENTED002", location=LOCATION):
        self.loop = loop
        self.ref = 1
        self.properties = {
            "VendorID": 0x0DA4,
            "Product": product,
            "SerialNumber": serial,
            "LocationID": location,
        }
        self.callback = None
        self.context = None
        self.incoming = bytearray()
        self.sent = []  # the output reports, as (report id, whole packet)
        self.matching = None
        self.matching_set = False
        self.manager_opened = False
        self.opened = False

    def IOHIDManagerCreate(self, allocator, options):
        return 1

    def IOHIDManagerSetDeviceMatching(self, manager, matching):
        self.matching, self.matching_set = matching, True

    def IOHIDManagerCopyDevices(self, manager):
        # The real manager returns nothing until SetDeviceMatching was called.
        return [self.ref] if self.matching_set else []

    def IOHIDManagerOpen(self, manager, options):
        # Must never be called: opening the manager grabs every HID device.
        self.manager_opened = True
        return 0

    def IOHIDDeviceGetProperty(self, ref, key):
        return self.properties.get(key)

    def IOHIDDeviceOpen(self, ref, options):
        if options & 1 and self.opened:
            return 0xE00002C7  # kIOReturnExclusiveAccess
        self.opened = True
        return 0

    def IOHIDDeviceClose(self, ref, options):
        self.opened = False
        self.callback = None
        return 0

    def IOHIDDeviceSetReport(self, ref, report_type, report_id, data, length):
        data = bytes(data[:length])
        self.sent.append((report_id, data))
        os.write(self.loop.slave, data.ljust(64, b"\0"))
        return 0

    def IOHIDDeviceRegisterInputReportCallback(self, ref, buffer, size, callback, context):
        self.callback, self.context = callback, context

    def IOHIDDeviceScheduleWithRunLoop(self, ref, run_loop, mode):
        pass

    def IOHIDDeviceUnscheduleFromRunLoop(self, ref, run_loop, mode):
        pass

    def deliver(self, seconds):
        """Hand one input report to the callback, if one can be read in time."""
        if self.callback is None:
            return 1
        deadline = time.monotonic() + seconds
        while len(self.incoming) < 64:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.loop.slave], [], [], remaining)[0]:
                return 1
            self.incoming += os.read(self.loop.slave, 64)
        packet = bytes(self.incoming[:64])
        del self.incoming[:64]
        report = (ctypes.c_uint8 * 64).from_buffer_copy(packet)
        self.callback(self.context, 0, self.ref, 0, packet[0], report, 64)
        return 0


class FakeFrameworksTest(unittest.TestCase):
    """A fake IOKit layer in place of the macOS frameworks."""

    def setUp(self):
        i18n.use("en")
        self.loop = FakeLoop({"/U/0/20200101/A.BPB": bytes(range(256)) * 70, "/EMPTY": b""})
        self.addCleanup(self.loop.close)
        self.iokit = FakeIOKit(self.loop)
        self.cf = FakeCF(self.iokit)
        patcher = mock.patch.object(macos, "_frameworks", lambda: (self.iokit, self.cf))
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_link(self, path=HID_PATH, timeout=2):
        link = macos.open_link(path, True, timeout)
        self.addCleanup(link.close)
        return link

    def no_answer(self):
        """A run loop that delivers nothing, for the timeout test."""
        return mock.patch.object(self.iokit, "deliver", return_value=1)


class HidTest(FakeFrameworksTest):
    def test_read_write_and_errors(self):
        content = bytes(range(256)) * 70  # packet numbers wrap around
        with mock.patch.object(sys, "platform", "darwin"), Watch(HID_PATH, hid=True, timeout=2) as watch:
            self.assertIsInstance(watch._link, macos.HidLink)
            self.assertEqual(watch.read("/U/0/20200101/A.BPB"), content)
            self.assertEqual(watch.read("/EMPTY"), b"")
            self.assertEqual(watch.notifications[0], b"\x03\x08\x32")
            self.assertEqual(watch.battery(), 80)
            with self.assertRaises(StatusError) as caught:
                watch.read("/missing")
            self.assertEqual(caught.exception.code, 103)
            watch.write("/EMPTY", content[:400])
            self.assertEqual(self.loop.files["/EMPTY"], content[:400])
        # IOKit gets the whole packet: the report id as argument and as byte 0.
        self.assertTrue(self.iokit.sent)
        self.assertEqual({report_id for report_id, _ in self.iokit.sent}, {1})
        self.assertEqual({len(data) for _, data in self.iokit.sent}, {64})
        self.assertTrue(all(data[0] == report_id for report_id, data in self.iokit.sent))

    def test_report_with_its_id_is_kept_as_it_is(self):
        link = self.open_link()
        raw = bytes([0x11, 5, 0]) + bytes(61)  # a 64-byte packet whose byte 0 is the id
        report = (ctypes.c_uint8 * 64).from_buffer_copy(raw)
        self.iokit.callback(self.iokit.context, 0, self.iokit.ref, 0, 0x11, report, 64)
        self.assertEqual(link._read_packet(), raw)

    def test_report_id_is_put_back_when_missing(self):
        link = self.open_link()
        data = bytes(range(1, 64))  # 63 bytes, and byte 0 is not the report id
        report = (ctypes.c_uint8 * 63).from_buffer_copy(data)
        self.iokit.callback(self.iokit.context, 0, self.iokit.ref, 0, 0x11, report, 63)
        self.assertEqual(link._read_packet(), bytes([0x11]) + data)

    def test_manager_matching_is_set_to_null(self):
        self.open_link()
        self.assertTrue(self.iokit.matching_set)
        self.assertIsNone(self.iokit.matching)

    def test_manager_is_never_opened(self):
        with mock.patch.object(macos, "_serial_ports", return_value=[]):
            self.open_link()
            macos.find_ports()
        self.assertFalse(self.iokit.manager_opened)

    def test_find_ports_lists_both_kinds(self):
        def fake_run(command, **kwargs):
            self.assertEqual(command[:2], ["ioreg", "-a"])
            return subprocess.CompletedProcess(command, 0, stdout=invented_plist(), stderr=b"")

        with mock.patch.object(macos, "subprocess", fake_subprocess(fake_run)):
            ports = macos.find_ports()
        self.assertEqual(
            [(p.path, p.hid) for p in ports],
            [
                ("/dev/cu.usbmodem1234501", False),
                ("/dev/cu.usbmodem7777701", False),
                (HID_PATH, True),
            ],
        )

    def test_unknown_port(self):
        with self.assertRaises(DeviceError):
            macos.open_link("0x9999", True, 1)

    def test_a_second_open_is_refused(self):
        # kIOHIDOptionsTypeSeizeDevice: the device is opened exclusively.
        self.open_link()
        with self.assertRaises(DeviceError):
            self.open_link()

    def test_timeout(self):
        link = self.open_link(timeout=0.2)
        with self.no_answer(), self.assertRaisesRegex(DeviceError, "timeout"):
            link.exchange(b"\x08\x80")  # a battery query, never answered

    def test_disconnected(self):
        link = self.open_link()
        report = (ctypes.c_uint8 * 63)()
        self.iokit.callback(self.iokit.context, 5, self.iokit.ref, 0, 0x11, report, 63)
        with self.assertRaisesRegex(DeviceError, "disconnected"):
            link.exchange(b"\x08\x80")


class FindPortsTest(unittest.TestCase):
    """A failure on one side must not hide the watches found on the other."""

    def setUp(self):
        i18n.use("en")

    def test_hid_failure_does_not_hide_a_serial_watch(self):
        serial = [Port("/dev/cu.usbmodem1234501", "Invented Watch", "INVENTED001")]
        with (
            mock.patch.object(macos, "_serial_ports", return_value=serial),
            mock.patch.object(macos, "_hid_ports", side_effect=DeviceError("no HID")),
        ):
            self.assertEqual(macos.find_ports(), serial)

    def test_serial_failure_does_not_hide_a_hid_watch(self):
        hid = [Port(HID_PATH, "Invented Loop", "INVENTED002", hid=True)]
        with (
            mock.patch.object(macos, "_serial_ports", side_effect=DeviceError("no ioreg")),
            mock.patch.object(macos, "_hid_ports", return_value=hid),
        ):
            self.assertEqual(macos.find_ports(), hid)

    def test_failure_is_raised_when_nothing_is_found(self):
        with (
            mock.patch.object(macos, "_serial_ports", side_effect=DeviceError("no ioreg")),
            mock.patch.object(macos, "_hid_ports", side_effect=DeviceError("no HID")),
            self.assertRaises(DeviceError),
        ):
            macos.find_ports()

    def test_no_watch_and_no_failure(self):
        with (
            mock.patch.object(macos, "_serial_ports", return_value=[]),
            mock.patch.object(macos, "_hid_ports", return_value=[]),
        ):
            self.assertEqual(macos.find_ports(), [])


if __name__ == "__main__":
    unittest.main()
