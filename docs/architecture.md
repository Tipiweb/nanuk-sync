# Architecture

| File in `src/nanuk_sync/` | Role |
|---|---|
| `wire.py` | reads and writes protobuf messages without a schema, keeping unknown fields |
| `device.py` | finds the devices, and speaks the file protocol over serial or HID |
| `sync.py` | copies new files to the computer; never writes to the watch |
| `data.py` | turns the copied files into sessions, points and days |
| `trends.py` | averages, records and [advice](advice.md) |
| `backup.py` | one verified file with everything, and its return |
| `export.py` | writes GPX and TCX |
| `settings.py` | reads, changes, backs up and restores settings |
| `i18n.py`, `locales/` | texts in each language |
| `cli.py` | the `nanuk` command |
| `web.py`, `static/` | the local web app: a small JSON API and one page |

## Choices

- **The raw files are the reference.** They are kept as the watch wrote them, and everything shown is computed from
  them. A better decoder therefore also improves old data.
- **Reading is generous, writing is strict.** Every write is limited to three settings files, backed up before, read
  back after, and undone if it differs.
- **A backup never destroys.** It is read again before it gets its name, does not replace another file, and is checked
  entirely before anything is restored. A file that is different on the computer stays as it is.
- **Local only.** The web server listens on the loopback address, checks the `Host` header, needs a random token and
  sends a strict content security policy.

## Where data is kept

| Directory | Content |
|---|---|
| `~/.local/share/nanuk-sync/<serial>/` | copy of the watch, with its own paths |
| `~/.local/state/nanuk-sync/backups/` | settings files saved before each change |

`XDG_DATA_HOME` and `XDG_STATE_HOME` are respected.
