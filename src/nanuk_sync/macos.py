"""macOS support: finding the watches and opening them.

Recent watches are serial ports. They are found by parsing the plist that
`ioreg -a -r -c IOUSBHostDevice -l` prints, and opened through their callout
device (/dev/cu.usbmodem*), with the same termios code as on Linux.

Older devices speak HID reports and have no device file on macOS. They are
found and opened with IOKit (IOHIDManager, IOHIDDevice) through ctypes, and
input reports arrive on a CoreFoundation run loop. Only the reading and
writing of packets happens here: the protocol stays in device._HidLink.
As on Linux, the report id is byte 0 of the packet; IOKit also takes it as
its own argument, and _read_packet puts it back if a report arrives without it.

The frameworks are loaded only on macOS, and only when first needed.
"""

from __future__ import annotations

import ctypes
import fcntl
import os
import plistlib
import re
import subprocess
import sys
import termios
import time
from pathlib import Path
from xml.parsers.expat import ExpatError

from .device import HID_PACKET, VENDOR_ID, DeviceError, Port, _HidLink, _Link, _SerialLink
from .i18n import t

_VENDOR = int(VENDOR_ID, 16)
_UTF8 = 0x08000100  # kCFStringEncodingUTF8
_CFNUMBER_INT = 9  # kCFNumberIntType
_OUTPUT = 1  # kIOHIDReportTypeOutput
_SEIZE = 1  # kIOHIDOptionsTypeSeizeDevice: exclusive access, as hidapi does by default
_DEFAULT_MODE = b"kCFRunLoopDefaultMode"  # the value of the kCFRunLoopDefaultMode constant

# void (*)(void *context, IOReturn result, void *sender, IOHIDReportType type,
#          uint32_t reportID, uint8_t *report, CFIndex reportLength)
_REPORT_CALLBACK = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_uint32,
    ctypes.POINTER(ctypes.c_uint8),
    ctypes.c_long,
)

_iokit = None
_cf = None


def application_support() -> Path:
    """The folder that takes the place of ~/.local/share on macOS."""
    return Path.home() / "Library" / "Application Support"


def preferred_languages() -> list[str]:
    """The user's languages, for when the terminal sets no LANG."""
    try:
        result = subprocess.run(
            ["defaults", "read", "NSGlobalDomain", "AppleLanguages"],
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return re.findall(r'"([^"]+)"', result.stdout)


def _frameworks():
    """Load IOKit and CoreFoundation, once. They exist only on macOS."""
    global _iokit, _cf
    if _iokit is None:
        if sys.platform != "darwin":
            raise DeviceError(t("error.iokit", reason=sys.platform))
        try:
            _iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
            _cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        except OSError as e:
            raise DeviceError(t("error.iokit", reason=e.strerror)) from e
        _declare(_iokit, _cf)
    return _iokit, _cf


def _declare(iokit, cf) -> None:
    """Declare the argument and result types of every function used."""
    iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    iokit.IOHIDManagerCreate.restype = ctypes.c_void_p
    iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    iokit.IOHIDManagerSetDeviceMatching.restype = None
    iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
    iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p
    iokit.IOHIDDeviceGetProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    iokit.IOHIDDeviceGetProperty.restype = ctypes.c_void_p
    iokit.IOHIDDeviceOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    iokit.IOHIDDeviceOpen.restype = ctypes.c_int
    iokit.IOHIDDeviceClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    iokit.IOHIDDeviceClose.restype = ctypes.c_int
    iokit.IOHIDDeviceSetReport.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_long,
    ]
    iokit.IOHIDDeviceSetReport.restype = ctypes.c_int
    iokit.IOHIDDeviceRegisterInputReportCallback.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_long,
        _REPORT_CALLBACK,
        ctypes.c_void_p,
    ]
    iokit.IOHIDDeviceRegisterInputReportCallback.restype = None
    iokit.IOHIDDeviceScheduleWithRunLoop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    iokit.IOHIDDeviceScheduleWithRunLoop.restype = None
    iokit.IOHIDDeviceUnscheduleFromRunLoop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    iokit.IOHIDDeviceUnscheduleFromRunLoop.restype = None
    cf.CFRetain.argtypes = [ctypes.c_void_p]
    cf.CFRetain.restype = ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
    cf.CFStringGetLength.restype = ctypes.c_long
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_ubyte
    cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
    cf.CFSetGetCount.restype = ctypes.c_long
    cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    cf.CFSetGetValues.restype = None
    # The value pointer is a void* in C; it always points to an int here.
    cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.POINTER(ctypes.c_int)]
    cf.CFNumberGetValue.restype = ctypes.c_ubyte
    cf.CFRunLoopGetCurrent.argtypes = []
    cf.CFRunLoopGetCurrent.restype = ctypes.c_void_p
    cf.CFRunLoopRunInMode.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_ubyte]
    cf.CFRunLoopRunInMode.restype = ctypes.c_long


# -- serial ports, from the ioreg plist --------------------------------------


def _walk(node):
    """Yield every dictionary of a plist tree, at any depth."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _number(value) -> int:
    """An integer from a plist, which may hold it as a number or a string."""
    if isinstance(value, int):
        return value
    try:
        return int(str(value), 0)
    except ValueError:
        return 0


def parse_ioreg(raw: bytes) -> list[Port]:
    """The serial ports in the plist printed by ioreg -a -r -c IOUSBHostDevice -l."""
    if not raw.strip():
        return []  # ioreg prints nothing when no USB device is connected
    try:
        tree = plistlib.loads(raw)
    except (plistlib.InvalidFileException, ExpatError) as e:
        raise DeviceError(t("error.ioreg", reason=e)) from e
    ports = {}
    for device in _walk(tree):
        if _number(device.get("idVendor")) != _VENDOR:
            continue
        product = device.get("USB Product Name") or ""
        serial = device.get("USB Serial Number") or product
        path = next((d["IOCalloutDevice"] for d in _walk(device) if "IOCalloutDevice" in d), None)
        if path:
            ports.setdefault(path, Port(path, product, serial))  # a hub can list a device twice
    return list(ports.values())


def _serial_ports() -> list[Port]:
    try:
        result = subprocess.run(
            ["ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l"],
            capture_output=True,
            check=True,
        )
    except OSError as e:
        raise DeviceError(t("error.ioreg", reason=e.strerror)) from e
    except subprocess.CalledProcessError as e:
        reason = e.stderr.decode("utf-8", "replace").strip() or str(e)
        raise DeviceError(t("error.ioreg", reason=reason)) from e
    return parse_ioreg(result.stdout)


# -- HID devices, through IOKit ------------------------------------------------


def _run_loop_mode(cf):
    """The default run loop mode, as a CFString we own and must release."""
    return cf.CFStringCreateWithCString(None, _DEFAULT_MODE, _UTF8)


def _property(cf, iokit, ref, name: str):
    """The value of one property of a device (not retained)."""
    key = cf.CFStringCreateWithCString(None, name.encode(), _UTF8)
    try:
        return iokit.IOHIDDeviceGetProperty(ref, key)
    finally:
        cf.CFRelease(key)


def _int_property(cf, iokit, ref, name: str) -> int:
    value = _property(cf, iokit, ref, name)
    if not value:
        return 0
    number = ctypes.c_int(0)
    cf.CFNumberGetValue(value, _CFNUMBER_INT, ctypes.pointer(number))
    return number.value


def _text_property(cf, iokit, ref, name: str) -> str:
    value = _property(cf, iokit, ref, name)
    if not value:
        return ""
    size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(value), _UTF8) + 1
    buffer = ctypes.create_string_buffer(size)
    if not cf.CFStringGetCString(value, buffer, size, _UTF8):
        return ""
    return buffer.value.decode("utf-8", "replace")


def _describe(cf, iokit, ref) -> dict:
    """The port fields of one device. The ref is retained for the caller."""
    cf.CFRetain(ref)
    product = _text_property(cf, iokit, ref, "Product")
    serial = _text_property(cf, iokit, ref, "SerialNumber") or product
    location = _int_property(cf, iokit, ref, "LocationID")
    return {"ref": ref, "path": f"0x{location:x}" if location else serial, "product": product, "serial": serial}


def _hid_devices() -> list[dict]:
    """The connected Polar HID devices. Each ref is retained: release it when done."""
    iokit, cf = _frameworks()
    manager = iokit.IOHIDManagerCreate(None, 0)
    if not manager:
        raise DeviceError(t("error.iokit", reason=t("error.iokit_code", code=0)))
    try:
        # NULL matching: every device, filtered by vendor id below. The manager is
        # never opened: that would grab keyboards too and ask for Input Monitoring.
        # It is never scheduled on a run loop either: it lists the devices without
        # one, and releasing a scheduled manager crashes the process.
        iokit.IOHIDManagerSetDeviceMatching(manager, None)
        devices = iokit.IOHIDManagerCopyDevices(manager)
        found = []
        if devices:
            try:
                refs = (ctypes.c_void_p * cf.CFSetGetCount(devices))()
                cf.CFSetGetValues(devices, refs)
                for ref in refs:
                    if ref and _int_property(cf, iokit, ref, "VendorID") == _VENDOR:
                        found.append(_describe(cf, iokit, ref))
            finally:
                cf.CFRelease(devices)
        return found
    finally:
        cf.CFRelease(manager)


# -- the links -----------------------------------------------------------------


class _MacFile:
    """Opening a device file on macOS: flock when it works, TIOCEXCL otherwise."""

    def _lock(self) -> None:
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise  # another process holds the port: never open it twice
        except OSError:
            # flock does not work on macOS device files: refuse a second open instead.
            exclusive = getattr(termios, "TIOCEXCL", None)
            if exclusive is not None:
                fcntl.ioctl(self._fd, exclusive)


class SerialLink(_MacFile, _SerialLink):
    """A serial watch on macOS, opened through its /dev/cu.usbmodem* callout device."""


class FileHidLink(_MacFile, _HidLink):
    """The HID packet protocol over a device file (test doubles, unusual setups)."""


class HidLink(_HidLink):
    """The HID packet protocol of older devices, over IOKit instead of a file.

    The ref comes retained from _hid_devices(); close() releases it. The device
    is opened exclusively (kIOHIDOptionsTypeSeizeDevice), so that a second
    process fails to open it, like the flock on Linux.
    """

    def __init__(self, info: dict, path: str, timeout: float):
        _Link.__init__(self, timeout)  # not a file: no _FileLink.__init__
        self.path = path
        self._reports: list[tuple[int, bytes]] = []
        self._failed = False
        self._iokit, self._cf = _frameworks()
        self._mode = _run_loop_mode(self._cf)
        self._ref = info["ref"]
        self._opened = False
        try:
            code = self._iokit.IOHIDDeviceOpen(self._ref, _SEIZE)
            if code != 0:
                raise DeviceError(t("error.open", path=path, reason=t("error.iokit_code", code=code)))
            self._opened = True
            self._report_buffer = (ctypes.c_uint8 * HID_PACKET)()  # kept: IOKit writes into it
            self._callback = _REPORT_CALLBACK(self._on_report)  # kept: IOKit calls it
            self._iokit.IOHIDDeviceRegisterInputReportCallback(
                self._ref, self._report_buffer, HID_PACKET, self._callback, None
            )
            self._iokit.IOHIDDeviceScheduleWithRunLoop(self._ref, self._cf.CFRunLoopGetCurrent(), self._mode)
        except Exception:
            self.close()
            raise

    def _on_report(self, context, result, sender, report_type, report_id, report, length) -> None:
        """Called by the run loop for each input report; keep it short."""
        if result == 0:
            self._reports.append((report_id, ctypes.string_at(report, length)))
        else:
            self._failed = True

    def _write_packet(self, packet: bytes) -> None:
        # IOKit takes the report id as an argument and also expects it as byte 0.
        code = self._iokit.IOHIDDeviceSetReport(self._ref, _OUTPUT, packet[0], packet, len(packet))
        if code != 0:
            raise DeviceError(t("error.io", reason=t("error.iokit_code", code=code)))

    def _read_packet(self) -> bytes:
        deadline = time.monotonic() + self.timeout
        while not self._reports:
            if self._failed:
                raise DeviceError(t("error.disconnected"))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DeviceError(t("error.timeout"))
            self._cf.CFRunLoopRunInMode(self._mode, remaining, True)
        report_id, data = self._reports.pop(0)
        # IOKit usually delivers the report id as byte 0; put it back when it does not.
        if len(data) == HID_PACKET - 1 and data[0] != report_id:
            data = bytes([report_id]) + data
        return data

    def close(self) -> None:
        if self._ref is None:
            return
        ref, self._ref = self._ref, None
        self._iokit.IOHIDDeviceUnscheduleFromRunLoop(ref, self._cf.CFRunLoopGetCurrent(), self._mode)
        if self._opened:
            self._iokit.IOHIDDeviceClose(ref, _SEIZE)
        self._cf.CFRelease(ref)
        self._cf.CFRelease(self._mode)


# -- entry points, called by device.py when sys.platform is "darwin" ----------


def _hid_ports() -> list[Port]:
    cf = _frameworks()[1]
    ports = []
    for info in _hid_devices():
        ports.append(Port(info["path"], info["product"], info["serial"], hid=True))
        cf.CFRelease(info["ref"])
    return ports


def find_ports() -> list[Port]:
    """The connected watches: serial ports from ioreg, HID devices from IOKit.

    A failure on one side must not hide the watches found on the other; it is
    raised only when nothing was found at all.
    """
    ports, errors = [], []
    for listing in (_serial_ports, _hid_ports):
        try:
            ports += listing()
        except DeviceError as e:
            errors.append(e)
    if not ports and errors:
        raise errors[0]
    return ports


def open_link(path: str, hid: bool, timeout: float) -> _Link:
    """Open the watch behind a port found by find_ports()."""
    if hid and not os.path.exists(path):
        # Not a file: the location id of an IOHID device. Find it again.
        cf = _frameworks()[1]
        for info in _hid_devices():
            if info["path"] == path:
                return HidLink(info, path, timeout)  # takes over the retained ref
            cf.CFRelease(info["ref"])
        raise DeviceError(t("error.open", path=path, reason=t("error.not_found")))
    return (FileHidLink if hid else SerialLink)(path, timeout)
