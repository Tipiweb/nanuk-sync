# Nanuk Sync

[Français](README.fr.md)

Your Polar watch, over USB, on Linux, without a Polar account and without the cloud. Nanuk is the polar bear in
Inuktitut.

- copy training sessions, sleep, activity and recovery data from the watch
- see them in a small web app that runs on your computer, or in the terminal
- follow your sleep, night heart rate and its variability, activity, heart rate zones and records over weeks or months
- get advice on sleep, recovery and activity that [explains its rules and sources](docs/advice.md)
- keep everything in one verified backup file
- export sessions to GPX or TCX, and days to CSV
- set the clock, the alarm, do not disturb, units, weight and more

In English and French. Written in Python (3.11+), with no dependencies.

![A session in the web app: track, heart rate and altitude](docs/images/session.jpg)

![Sleep in the web app: stages of the night, bedtimes and heart rate](docs/images/sleep.jpg)

*Invented data, from the [demo](CONTRIBUTING.md#try-it-without-a-watch).*

> [!WARNING]
> This is an unofficial project, not affiliated with or endorsed by Polar Electro. It writes to the watch through an
> undocumented protocol. Use it at your own risk.

## Install

```sh
git clone https://github.com/Tipiweb/nanuk-sync.git
cd nanuk-sync
pipx install .
sudo cp udev/70-nanuk-sync.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Then plug the watch in again. The udev rule gives you access to the watch and keeps ModemManager from talking to it.

## Use

```sh
nanuk web                       # open the web app
nanuk sync                      # copy new data, set the clock if it is off
nanuk sessions                  # list sessions
nanuk export -f gpx -o ~/gpx    # export them all
nanuk days > days.csv
nanuk advice                    # compare the last days with recommendations and your past
nanuk records
nanuk backup                    # save all the copied data in one file
nanuk settings                  # show the settings and their possible values
nanuk set alarm.time=06:30 alarm.mode=weekdays
```

`nanuk --help` lists the other commands. The language is the system's; use `--lang en` or `--lang fr` to change it. The
web app has its own language menu.

Data is kept in `~/.local/share/nanuk-sync`; use `--dir` to change it. Each device has its own directory there, named
after its serial number, and files deleted from the watch are kept. With several devices, add `--device SERIAL` before
the command.

### Changing settings

`nanuk set` shows the changes and asks before writing. It replaces only the fields you change and keeps everything
else, including fields it does not know. Before each write the previous file is saved in
`~/.local/state/nanuk-sync/backups`; after it, the file is read back and compared. To undo a change:

```sh
nanuk restore ~/.local/state/nanuk-sync/backups/<file>
```

If you also use Polar Flow, its next sync may replace these settings with its own.

### Backups

`nanuk backup` writes one zip file with the data of all your devices and your previous settings, then reads it again to
check it. `nanuk verify FILE` checks it later, and `nanuk import FILE` brings it back: it adds the files that are missing
and never replaces an existing one. The web app does the same under *Settings*. Backups are not encrypted: keep them in a
safe place.

### Privacy

The web app listens on `127.0.0.1` only, needs the token in the address it prints, and loads nothing from the internet.
That is also why tracks are drawn without a map background. Copied data is readable by your user only, but it is not
encrypted.

## Supported devices

| Device | USB | Read | Change settings and clock |
|---|---|---|---|
| Grit X Pro (`INW3N_V2`) | serial | tested | clock tested; settings rewritten unchanged, not yet confirmed on screen |
| Other recent watches (Vantage, Ignite, Pacer...) | serial | should work | should work, untested |
| Loop 2 | HID | tested (the first sync takes a few minutes) | clock tested; settings written and read back |
| Other older devices (Loop, M200, M400, M430, V800...) | HID | should work, untested | should work, untested |

Do you have another model? Please [report it](https://github.com/Tipiweb/nanuk-sync/issues/new/choose), whether it works
or not.

## Contributing

Translations, reports about other models and code are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). What is planned
is in [ROADMAP.md](ROADMAP.md), and how the watch talks is in [docs/protocol.md](docs/protocol.md).

## Thanks

To the projects that documented these watches first: [cmaion/polar](https://github.com/cmaion/polar),
[loophole](https://github.com/rsc-dev/loophole), [bipolar](https://github.com/pcolby/bipolar), and to Polar for its
[BLE SDK](https://github.com/polarofficial/polar-ble-sdk). No code from them is included here.

## License

[MIT](LICENSE). Polar, Grit X and Loop are trademarks of Polar Electro Oy.
