# Architecture

| File in `src/nanuk_sync/` | Role |
|---|---|
| `wire.py` | reads and writes protobuf messages without a schema, keeping unknown fields |
| `device.py` | finds the devices, and speaks the file protocol over serial or HID |
| `macos.py` | on macOS: finds the watches (ioreg, IOKit) and opens them; macOS folders |
| `sync.py` | copies new files to the computer; never writes to the watch |
| `data.py` | turns the copied files into sessions, points, days and nights |
| `trends.py` | averages, records and [advice](advice.md) |
| `backup.py` | one verified file with everything, and its return |
| `encryption.py` | runs `age` for optional encrypted backups, verification and import |
| `export.py` | writes GPX and TCX |
| `routes.py` | imports a GPX file as a route on the watches that support it |
| `settings.py` | reads, changes, backs up and restores settings |
| `i18n.py`, `locales/` | texts in each language |
| `cli.py` | the `nanuk` command |
| `web.py`, `static/` | the local web app: a small JSON API and one page |

## Choices

- **The raw files are the reference.** They are kept as the watch wrote them, and everything shown is computed from
  them. A better decoder therefore also improves old data.
- **Reading is generous, writing is strict.** Settings writes are limited to three files, backed up before, read
  back after, and undone if they differ. A route is only written under numbers that are free, never over a file.
- **A backup never destroys.** It is read again before it gets its name, does not replace another file, and is checked
  entirely before anything is restored. A file that is different on the computer stays as it is.
- **Encryption stays outside Nanuk.** The checked zip and decrypted copies live only in private temporary directories.
  `age` runs with an argument list and keeps the terminal for hardware keys. Encrypted files are published with mode
  0600 and never replace a file. Without an identity, only their presence and size can be checked. Most tests use a
  fake `age`; one real-`age` round trip is optional, and real hardware-key plugins are untested.
- **A start date hides, never deletes.** Days before it are neither copied nor shown; their files stay on the computer
  and in backups.
- **Local only.** The web server listens on the loopback address, checks the `Host` header, needs a random token and
  sends a strict content security policy.

## Where data is kept

| Directory | Content |
|---|---|
| `~/.local/share/nanuk-sync/<serial>/` | copy of the watch, with its own paths |
| `~/.local/share/nanuk-sync/<serial>/start-date.json` | first day shown and copied, when one was set |
| `~/.local/state/nanuk-sync/backups/` | settings files saved before each change |

`XDG_DATA_HOME` and `XDG_STATE_HOME` are respected. On macOS, both live under
`~/Library/Application Support/nanuk-sync/`: the copies in it, the settings backups in its `backups` folder.

## macOS

`device.py` delegates to `macos.py` when `sys.platform` is `darwin`. Serial watches are found by parsing the plist of
`ioreg -a -r -c IOUSBHostDevice -l` and opened through their `/dev/cu.usbmodem*` callout device, with the same termios
code as on Linux. Older HID devices have no device file on macOS: `macos.py` finds them with IOHIDManager and talks to
them with IOHIDDevice through ctypes, receiving input reports on a CoreFoundation run loop. The packet protocol stays
in `device._HidLink`; only the reading and writing of packets differs (the report id is byte 0 on both systems, and
IOKit also takes it as an argument). The IOKit and CoreFoundation frameworks are loaded only on macOS. This code has
not been tried with a real device.
