# Changelog

This project follows [semantic versioning](https://semver.org). Before 1.0, anything may change.

## 0.1.0 (unreleased)

First version.

- Copy of sessions, sleep, activity and recovery data over USB, for recent watches and older HID devices
- Clock and up to 23 settings, with backup, verification and restore
- Export to GPX, TCX and CSV
- Trends over weeks and months for sleep, night heart rate, variability, activity and heart rate zones
- Records, and advice with its rules and sources
- Backup of all the copied data in one verified file
- Optional backup encryption with age, including encrypted verify and import
- Sleep from the activity classes of devices without SLEEPRES (such as the Loop 2), without stages
- A start date per device (`nanuk start-date`): earlier days are neither copied nor shown, and nothing is deleted
- Local web app
- Import of a GPX file as a route on the watches that support it, with the commands `routes`,
  `import-route`, `export-route` and `remove-route` (experimental: the watch accepts the files,
  but that it shows the new route is not confirmed yet)
- English and French
- macOS support: serial watches through ioreg and /dev/cu.usbmodem*, older HID devices through IOKit; folders under
  ~/Library/Application Support. Not yet tried with a real device
