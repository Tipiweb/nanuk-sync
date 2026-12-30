"""Call the real ioreg and IOKit on a Mac without a watch: the unit tests use fakes only.

A wrong call through ctypes crashes the whole process, which no fake can show.
The devices already there stand in for a watch: they are listed, never opened,
and only their number is printed.
"""

import ctypes

from nanuk_sync import macos

print("watches:", len(macos.find_ports()))
iokit, cf = macos._frameworks()
manager = iokit.IOHIDManagerCreate(None, 0)
iokit.IOHIDManagerSetDeviceMatching(manager, None)
devices = iokit.IOHIDManagerCopyDevices(manager)
refs = (ctypes.c_void_p * (cf.CFSetGetCount(devices) if devices else 0))()
if devices:
    cf.CFSetGetValues(devices, refs)
vendors = {macos._int_property(cf, iokit, ref, "VendorID") for ref in refs}
if devices:
    cf.CFRelease(devices)
cf.CFRelease(manager)
print("HID devices:", len(refs))
for vendor in vendors:
    macos._VENDOR = vendor
    for _ in range(5):
        found = len(macos._hid_ports())
    print("described after the manager is gone:", found)
    assert found, "a device seen by IOKit is not listed"
