# Architecture

| File in `src/nanuk_sync/` | Role |
|---|---|
| `wire.py` | reads and writes protobuf messages without a schema, keeping unknown fields |
| `device.py` | finds the devices, and speaks the file protocol over serial or HID |
| `macos.py` | on macOS: finds the watches (ioreg, IOKit) and opens them; macOS folders |
| `bluetooth.py` | on Linux: finds the paired watches through BlueZ and reads their files over Bluetooth |
| `scale.py` | on Linux: reads one weight from a paired Polar Balance scale, through BlueZ; [weigh-ins](weight.md) |
| `sync.py` | copies new files to the computer; never writes to the watch |
| `auto.py` | `nanuk auto`: copies by itself when a watch is plugged in, and starts at login |
| `data.py` | turns the copied files into sessions, points, days and nights |
| `weight.py` | keeps the weigh-ins of each device, one small file per weigh-in; [weigh-ins](weight.md) |
| `trends.py` | averages, records and [advice](advice.md) |
| `home.py` | the home page: last night, heart at night, activity, weight, last session and week, with its sentences; [rules](advice.md) |
| `heart.py` | the heart rate over a day, and the [expected range](heart.md) of an optional, separate model |
| `timestral_run.py` | run by that separate Python, never imported |
| `answers.py` | turns a (metric, measure, period) choice into computed sentences, without AI or network; [rules](answers.md) |
| `ask.py` | turns a question into (metric, measure, period) with Ollama on this computer only, sending no health data; `answers.py` computes the figures; [limits](ask.md) |
| `report.py` | a summary of a calendar week or month, next to the previous one |
| `backup.py` | one verified file with everything, and its return |
| `encryption.py` | runs `age` for optional encrypted backups, verification and import |
| `export.py` | writes GPX and TCX |
| `routes.py` | imports a GPX file as a route on the watches that support it |
| `settings.py` | reads, changes, backs up and restores settings |
| `i18n.py`, `locales/` | texts in each language |
| `cli.py` | the `nanuk` command |
| `web.py`, `static/` | the local web app: a small JSON API and one page |
| `running.py` | the note that Nanuk is already running on a port: one small private file per port, checked with the server before it is trusted |
| `window.py` | `nanuk app`: the same web app in a window of its own (GTK 3 and WebKit2GTK through PyGObject, optional; without them, the browser) |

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
- **One copy at a time, and never two programs on one port.** `nanuk auto` reuses the code of `nanuk sync`
  (`cli.sync_port`) and opens one port at a time. Opening a port takes an exclusive lock, so a watch held by the web
  app or by another program is reported in one line and tried again later, with a pause that grows up to ten
  minutes.
- **Local only.** The web server listens on the loopback address, checks the `Host` header, needs a random token and
  sends a strict content security policy.
- **AI questions stay on this computer, and the model never sees health data.** `ask.py` sends only the question,
  the names of the measurements and the months that hold data to Ollama at `127.0.0.1:11434`, never through a proxy
  or redirect. The model only chooses (metric, measure, period) among fixed lists; `answers.py` computes every
  figure and every judgement, so no shown word comes from the model. Cloud, removed and unknown models are refused,
  with the local list checked again before the chat request. Nanuk Sync keeps no question or answer, and the web
  app holds no device lock while the model thinks.
- **Heavy models stay outside Nanuk.** PyTorch and Timestral are never dependencies: `heart.py` starts a separate Python that the
  person installed, passes numbers without dates through a pipe, and checks the answer. Without it, only the range is missing.

## Where data is kept

| Directory | Content |
|---|---|
| `~/.local/share/nanuk-sync/<serial>/` | copy of the watch, with its own paths |
| `~/.local/share/nanuk-sync/<serial>/start-date.json` | first day shown and copied, when one was set |
| `~/.local/share/nanuk-sync/<serial>/weight/` | the weigh-ins, one file each, in kilograms |
| `~/.local/share/nanuk-sync/<serial>/settled.json` | the day before which the copied days were already over; a copy over Bluetooth does not list them again |
| `~/.local/state/nanuk-sync/backups/` | settings files saved before each change |
| `~/.config/systemd/user/nanuk-sync-auto.service`, or `~/Library/LaunchAgents/nanuk-sync-auto.plist` | the file that starts `nanuk auto` at login, when `--install` was used |

`XDG_DATA_HOME` and `XDG_STATE_HOME` are respected. On macOS, both live under
`~/Library/Application Support/nanuk-sync/`: the copies in it, the settings backups in its `backups` folder.

## Copies from the web app

A copy runs in its own thread, because a first one over Bluetooth takes longer than a browser waits for an answer. `POST
/api/SERIAL/sync` starts it and `GET` tells how far it is, so a page that is loaded again finds it. When the server stops,
the copy is stopped too and the watch is told that the sync is not completed.

## Bluetooth

Nothing connects to a watch over Bluetooth by itself: only `nanuk sync --bluetooth` and the button of the web app do. The
web app asks BlueZ which watches are paired, near or not, and lets the cable win: it is faster and sets the clock. `bluetooth.py` holds a D-Bus client of its own, because Python's standard library has none: it
makes the few calls that BlueZ needs, and receives the two sockets that carry the packets. BlueZ and the computer's
settings do the pairing. The link refuses any request but a read. Around the reads, `open_link` sends the messages that
announce a sync and end it. They are constants, because a message close to them resets the watch. The sync is ended as
"completed" when the copy went to its end, and as "not completed" after an error or Ctrl+C. A file with a lost packet is
read again, twice at most, and never kept with a hole.

Listing hundreds of days is slow over Bluetooth. A copy that goes to its end writes `settled.json`, and the next copy over
Bluetooth skips the days before that date which exist on the computer. It also trusts the size of the files above 4 kB
outside day folders, such as `AUTOS`. A copy over USB always looks at everything. If the file is missing or damaged, every
day is looked at.

## macOS

`device.py` delegates to `macos.py` when `sys.platform` is `darwin`. Serial watches are found by parsing the plist of
`ioreg -a -r -c IOUSBHostDevice -l` and opened through their `/dev/cu.usbmodem*` callout device, with the same termios
code as on Linux. Older HID devices have no device file on macOS: `macos.py` finds them with IOHIDManager and talks to
them with IOHIDDevice through ctypes, receiving input reports on a CoreFoundation run loop. The packet protocol stays
in `device._HidLink`; only the reading and writing of packets differs (the report id is byte 0 on both systems, and
IOKit also takes it as an argument). The IOKit and CoreFoundation frameworks are loaded only on macOS. This code has
not been tried with a real device.

`nanuk auto` looks for devices every 60 seconds on macOS against 30 on Linux, because each look runs `ioreg` and
enumerates the HID devices through IOKit, which costs CPU; a watch plugged in is seen within a minute either way.
Serial ports are opened exclusively (flock, or TIOCEXCL where flock does not work), and HID devices with
kIOHIDOptionsTypeSeizeDevice, so two programs cannot talk to the same watch.