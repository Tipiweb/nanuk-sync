# Nanuk Sync

[Français](README.fr.md)

Your Polar watch, over USB, on Linux and macOS (and over Bluetooth on Linux, experimental), without a Polar account and without the cloud. Nanuk is the polar
bear in Inuktitut.

- copy training sessions, sleep, activity and recovery data from the watch
- see them in a small web app that runs on your computer, or in the terminal
- open on a home page of widgets that you arrange, with a plain sentence about your last night compared with your own past
- follow your sleep, night heart rate and its variability, breathing at night, activity, heart rate zones and records over
  weeks or months
- sum up a calendar week or month next to the previous one, in the terminal or on a printable page
- get advice on sleep, recovery and activity that [explains its rules and sources](docs/advice.md)
- see your heart rate over a whole day, from what the watch [measures by itself](docs/heart.md)
- weigh in on a paired Polar Balance scale and keep the weights with your own data ([docs/weight.md](docs/weight.md))
- see what is unusual for you, compared with your own past
- ask questions about your data and get [computed answers](docs/ask.md), from menus or in your own words (optional, with an
  AI that runs on your computer)
- keep everything in one verified backup file
- export sessions to GPX or TCX, and days to CSV
- see the routes of the watch, add one from a GPX file, export or remove them (experimental)
- set the clock, the alarm, do not disturb, units, weight and more

In English and French. Written in Python (3.11+), with no dependencies.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/home-dark.en.jpg">
  <img alt="The home page: widgets for the last night, the heart, breathing, activity, weight and the last session" src="docs/images/home.en.jpg">
</picture>

![A session: track, heart rate, altitude and speed](docs/images/session.en.jpg)

![Sleep: stages of the night, bedtimes and waking times](docs/images/sleep.en.jpg)

**[Try it in your browser](https://tipiweb.github.io/nanuk-sync/)**, with the same invented data and nothing to install.

> [!WARNING]
> This is an unofficial project, not affiliated with or endorsed by Polar Electro. It writes to the watch through an
> undocumented protocol. Use it at your own risk.

## Install

**On a Mac**, follow the [step-by-step guide](docs/mac.md), even if you have never opened the Terminal. With
[Homebrew](https://brew.sh) and an Apple chip, one line is enough: `brew install tipiweb/tap/nanuk-sync`.

**On Linux**, one of two ways is enough.

The [.deb package](docs/linux.md), on Debian 12 or later and Ubuntu 24.04 or later, installs the command, the udev rule and
an icon that opens Nanuk in a window of its own. Download it from the
[latest release](https://github.com/Tipiweb/nanuk-sync/releases/latest) and double-click it.

Or use [uv](https://docs.astral.sh/uv/getting-started/installation/) (or `pipx install` with the same address):

```sh
uv tool install https://github.com/Tipiweb/nanuk-sync/releases/download/v0.2.0/nanuk_sync-0.2.0-py3-none-any.whl
curl -LO https://github.com/Tipiweb/nanuk-sync/releases/download/v0.2.0/70-nanuk-sync.rules
sudo cp 70-nanuk-sync.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Then plug the watch in again. The udev rule gives you access to the watch and keeps ModemManager from talking to it.

To install the version in development: `uv tool install git+https://github.com/Tipiweb/nanuk-sync`.
`uv tool uninstall nanuk-sync` removes the program and leaves your data.

## Use

```sh
nanuk web                       # open the web app
nanuk app                       # the same in a window of its own (Linux)
nanuk sync                      # copy new data, set the clock if it is off
nanuk sync --bluetooth          # copy from a paired watch without a cable (Linux, experimental)
nanuk auto                      # copy by itself, each time the watch is plugged in
nanuk sessions                  # list sessions
nanuk export -f gpx -o ~/gpx    # export them all
nanuk days > days.csv
nanuk heart                     # heart rate over the last day measured
nanuk weight                    # list the weigh-ins; --weigh takes one, --remove ID removes one
nanuk advice                    # compare the last days with recommendations and your past
nanuk ask "Do I sleep enough?"   # computed by Nanuk; a local AI only reads the question
nanuk records
nanuk report                    # sum up the week next to the previous one (--month for the month)
nanuk backup                    # save all the copied data in one file
nanuk start-date 2026-12-31     # ignore the days before this date (nothing is deleted)
nanuk settings                  # show the settings and their possible values
nanuk set alarm.time=06:30 alarm.mode=weekdays
nanuk routes                    # list the routes on the watch
nanuk import-route walk.gpx     # import a GPX file as a route (experimental)
```

`nanuk --help` lists the other commands. The language is the system's; use `--lang en` or `--lang fr` to change it. The
web app has its own language menu.

Data is kept in `~/.local/share/nanuk-sync` on Linux and in `~/Library/Application Support/nanuk-sync` on a Mac; use
`--dir` to change it. Each device has its own directory there, named after its serial number, and files deleted from
the watch are kept. With several devices, add `--device SERIAL` before the command. A start date (`nanuk start-date 2026-12-31`, `nanuk start-date --clear` to remove it, also in the web app
under *Settings*) hides and skips the days before it, which helps with a watch that had a previous owner: nothing is
ever deleted, on the watch or on the computer, and a backup still contains everything.

### Automatic copy

`nanuk auto` runs until Ctrl+C and copies each watch once when it is plugged in, then again after six hours; a busy
or unplugged watch is tried again later, and a desktop notification ends a copy when that is simple.
`nanuk auto --install` starts it at login, and `nanuk auto --uninstall` removes that. While the automatic copy runs,
the web app cannot use the watch, and the other way round: a port is opened exclusively.

### Bluetooth

On Linux, `nanuk sync --bluetooth` copies from a recent watch without a cable, into the same folder as over USB. Pair
the watch first: close Polar Flow on the phone and turn off its Bluetooth, choose *Pair and sync phone* on the watch,
then pick the watch in the Bluetooth settings of the computer.

- Nanuk announces a sync to the watch, as Polar Flow does, then only reads: the clock, the settings and the routes still
  need the cable, and `nanuk auto` uses USB.
- In the web app, *Sync* uses the cable when the watch is plugged in, or else Bluetooth when it is paired. *Settings* can
  keep it to USB.
- If the watch cannot be reached, open *Pair and sync phone* on it again.
- If the connection is lost, the files already copied are kept, and the next copy does not read the past days again.
- The first copy goes through all the days of the watch and takes several minutes. The next copies over Bluetooth look
  only at the last days, at the days that are missing on the computer and at the files that grew.
- The day in progress can be incomplete. A later copy completes it.

**Experimental**: a Grit X Pro gave all its files, 305 days and 5.8 MB, in under seven minutes, and the past days were
the same as over USB. The next copy took 37 seconds. No other watch has been tried. Whether this changes what Polar Flow
copies next is not known.

### Changing settings

`nanuk set` shows the changes and asks before writing. It replaces only the fields you change and keeps everything
else, including fields it does not know. Before each write the previous file is saved in
`~/.local/state/nanuk-sync/backups` on Linux, in the `backups` folder of the data folder on a Mac; after it, the file
is read back and compared. To undo a change:

```sh
nanuk restore ~/.local/state/nanuk-sync/backups/<file>
```

If you also use Polar Flow, its next sync may replace these settings with its own.

### Routes

On the watches that support them (known: Grit X Pro), `nanuk import-route FILE.gpx` writes a GPX
track as a route and asks before writing; `nanuk routes` lists them, `nanuk export-route NUMBER -o
FILE.gpx` writes one back to a file, and `nanuk remove-route NUMBER` removes one after asking.
Tracks longer than 500 points are simplified, but the length is still the one computed on the
original track.

The *Routes* page of the web app does the same: it draws each route with its climb and altitudes, and shows a GPX file
before it is sent. Komoot and most hiking sites can export GPX files.

**Experimental**: tried once, on one Grit X Pro. The new route does show on the watch, but it was not there when we first
looked, only later the same day. In between, the watch refused some requests as busy, for a reason we do not know.

### Backups

`nanuk backup` writes one zip file with the data of all your devices and your previous settings, then reads it again to
check it. `nanuk verify FILE` checks it later, and `nanuk import FILE` brings it back: it adds the files that are missing
and never replaces an existing one. The web app does the same under *Settings*. Without encryption options, backups are
not encrypted: keep them in a safe place.

#### Encrypted backups

Install [age](https://age-encryption.org) (`apt install age` or `brew install age`), then give one or more public
recipients. This example uses two; replace the invented placeholders with your own public keys:

```sh
nanuk backup --recipient age1... --recipient age1yubikey1... backup.zip.age
nanuk verify backup.zip.age --identity key.txt
nanuk import backup.zip.age --identity key.txt
```

`--recipients-file FILE` passes a recipient file to `age -R`, and age plugins such as age-plugin-yubikey support
hardware keys. Never put an `AGE-SECRET-KEY-...` private key on a command line; `--identity` names a file. With no FILE,
the default encrypted name ends in `.zip.age`. Files are mode 0600 and are never overwritten. The zip is checked before
encryption, in a private temporary folder that is then removed, as when a backup is decrypted; afterwards only the encrypted file's presence and size are checked, so use `nanuk verify` for a full check.
With one recipient, Nanuk warns without blocking: losing that key loses the backup. Add a second recipient and keep the
keys separately. Most encryption tests use a fake `age`; one real-`age` round trip runs when age is installed.
Hardware-key plugins have not been tested on a real key.

### Questions about your data

`nanuk ask` and the assistant of the *Home* tab compute an answer from a few choices: a measurement, a calculation, a
period and, for the sessions, a sport. The menus need no AI: `nanuk ask --metric sleep --period last_28_days`. To ask in
your own words ("how am I doing?", "do I sleep better after sport?", then "and in May?"), install
[Ollama](https://ollama.com) and a model yourself; Nanuk never downloads one. The model, on your computer only, then just
makes these choices: it receives your question and the one before, the names of the measurements and of your sports, and
the months it can choose, never a value, and it writes nothing that is shown. `nanuk ask --prompt "…"` prints exactly
what it would get. It can still misread a question: each answer starts with what was understood, and the menus correct
it. This is not medical advice.

### Privacy

The web app listens on `127.0.0.1` only, needs the token in the address it prints, and loads nothing from the internet.
That is also why tracks are drawn without a map background. Copied data is readable by your user only, but it is not
encrypted.

## Supported devices

| Device | State |
|---|---|
| Grit X Pro | **works**: copy, clock, alarm; Bluetooth and GPX routes are experimental |
| Loop 2 | **works**: copy, clock, alarm; sleep is estimated, without stages |
| Other recent watches (Vantage, Ignite, Pacer...) | should work, nobody has tried |
| Other older devices (Loop, M200, M400, M430, V800...) | should work, nobody has tried |

One device of each was tried, on Linux; no watch has been plugged into a Mac yet. [Tested watches](docs/watches.md) says
what was checked on each, and how to try yours without changing anything on it.

Do you have another model? Please [report it](https://github.com/Tipiweb/nanuk-sync/issues/new?template=device.yml), whether it
works or not.

## Contributing

Translations, reports about other models and code are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). What is planned
is in [ROADMAP.md](ROADMAP.md), and how the watch talks is in [docs/protocol.md](docs/protocol.md).

## Thanks

To the projects that documented these watches first: [cmaion/polar](https://github.com/cmaion/polar),
[loophole](https://github.com/rsc-dev/loophole), [bipolar](https://github.com/pcolby/bipolar), and to Polar for its
[BLE SDK](https://github.com/polarofficial/polar-ble-sdk). No code from them is included here.

## License

[MIT](LICENSE). Polar, Grit X and Loop are trademarks of Polar Electro Oy.
