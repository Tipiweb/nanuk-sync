# Changelog

This project follows [semantic versioning](https://semver.org). Before 1.0, anything may change.

## Unreleased

- A new look for the web app: a slow aurora behind the page (it can be stopped in the settings, and it stays still when
  the system asks for less motion), larger figures, and a ring to sync that shows the battery, then how far the copy is
- The widgets of the home page are moved with the mouse. *Customize* hides them, and moves them with a finger or the
  arrow keys. The last night tells the time asleep, the time in bed and the length of each stage, and the activity shows
  today's steps at once
- The assistant is on the home page, in place of the *Questions* tab. Four questions are answered without any AI model;
  the model is chosen in the settings
- The assistant understands much more: how you are doing in general, what it can do, deep and REM sleep, breathing,
  distance, calories and weight, one sport, a day of the week, the nights after sport, yesterday and the week before. A
  question can follow the one before ("and in May?"). The figures are still all computed by Nanuk Sync, and
  `nanuk ask --sport` does it without any AI ([docs/ask.md](docs/ask.md), [docs/answers.md](docs/answers.md))
- A *Routes* page in the web app, for the watches that support them: each route with its track, distance, climb and
  altitudes. Drop a GPX file, look at it, name it and send it to the watch, export a route or remove it (still
  experimental)
- The settings are in five pages, with a menu at the left: the watch, the profile, the application, the assistant and
  the data
- The settings of the watch are shown without the cable, as they were last copied. They unlock when it is plugged in
- The settings tell where the data is, how much there is, and that an update does not touch it. A device can be named
- An online demo of the web app with invented data: https://tipiweb.github.io/nanuk-sync/
- The list of the tested watches, with what was checked on each and how to try another one ([docs/watches.md](docs/watches.md))
- Install on a Mac with one line, with Homebrew: `brew install tipiweb/tap/nanuk-sync`
- The form to report a device on GitHub, which had a syntax error, is repaired and simpler to fill in

## 0.2.0 (2026-12-31)

**New**

- Nanuk as an application on Linux: a .deb package with an icon in the menu, the udev rule, and `nanuk app`, which opens
  the web app in a window of its own ([docs/linux.md](docs/linux.md)). It uses GTK and WebKit from the system; without
  them, `nanuk app` opens the browser
- A home page in the web app, in place of *Overview*: widgets for the last night, the heart rate, its variability and the
  breathing at night, the nervous balance, activity, weight, the last session and the week. Each opens its detail, and
  *Customize* hides or moves them. One or two sentences compare the last night with your own past, without a score
  ([docs/advice.md](docs/advice.md))
- Copy over Bluetooth on Linux from a paired recent watch, with `nanuk sync --bluetooth` or from the web app when the
  watch is not plugged in. It announces a sync, then only reads (experimental: tried with a Grit X Pro only)
- Body weight from a paired Polar Balance scale (Linux): `nanuk weight` and the *Home* tab keep the weigh-ins of
  each device, one small file per weigh-in, in kilograms. The scale sends one weight, keeps no history and does not
  know who is on it, so a weigh-in belongs to the device it was started from ([docs/weight.md](docs/weight.md)).
  Tested with one Polar Balance (firmware 1.00)
- Questions about your data, with an answer computed by Nanuk Sync: `nanuk ask` and the *Questions* tab. Choose a
  measurement, a calculation and a period in the menus, or write your question: an AI model on your computer, with Ollama,
  then only makes that choice. It never sees your data and writes no figure; models that run elsewhere are refused
- The heart rate over a day, from what the watch measures by itself: `nanuk heart` and the *Activity* tab. Optionally, the
  range that a separately installed forecasting model expected
- The breathing rate at night and the nervous balance that the watch computes, on the home page and in the *Sleep* tab.
  Seen on a Grit X Pro; the watch leaves the balance out when it has too few recent nights
- What is unusual for you: sleep, bedtime, night heart rate, variability and steps compared with your own past, in
  `nanuk advice` and in the web app

**Changed**

- `nanuk web` started twice opens the page that is already there, instead of "Address already in use"
- The web app shows how far a copy is. The language is now in *Settings*, with a choice to use USB only
- A route imported from a GPX file is confirmed to show on the screen of a Grit X Pro, and `remove-route` to remove it and
  nothing else; the texts say so
- A changed alarm time is confirmed on the screen of a Grit X Pro

## 0.1.0 (2026-12-30)

First version.

- Copy of sessions, sleep, activity and recovery data over USB, for recent watches and older HID devices
- Automatic copy with `nanuk auto`: each watch is copied once when it is plugged in, then every six hours; a busy,
  held or unplugged watch does not stop the loop and is tried again with growing pauses; a desktop notification
  ends a copy when that is simple
- `nanuk auto --install` starts the copy at login (systemd user unit on Linux, LaunchAgent plist on macOS, never
  sudo, never replacing a file it did not write) and `--uninstall` removes only that file
- Clock and up to 23 settings, with backup, verification and restore
- Export to GPX, TCX and CSV
- Trends over weeks and months for sleep, night heart rate, variability, activity and heart rate zones
- Records, and advice with its rules and sources
- A summary of a calendar week or month next to the previous one: `nanuk report` (`--month` for the month),
  and a printable *Report* / *Bilan* tab in the web app
- Backup of all the copied data in one verified file
- Optional backup encryption with age, including encrypted verify and import
- Sleep from the activity classes of devices without SLEEPRES (such as the Loop 2), without stages
- A start date per device (`nanuk start-date`): earlier days are neither copied nor shown, and nothing is deleted
- Local web app
- Import of a GPX file as a route on the watches that support it, with the commands `routes`,
  `import-route`, `export-route` and `remove-route` (experimental: the watch accepts the files,
  but that it shows the new route is not confirmed yet)
- English and French, with a step-by-step guide for the Mac
- macOS support: serial watches through ioreg and /dev/cu.usbmodem*, older HID devices through IOKit; folders under
  ~/Library/Application Support. Not yet tried with a real watch
