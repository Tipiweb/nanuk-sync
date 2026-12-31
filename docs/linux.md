# Nanuk Sync on Linux

For someone who has never opened the Terminal. On Debian 12 or later, and Ubuntu 24.04 or later.
Allow ten minutes the first time.

> [!NOTE]
> The .deb is built, installed and removed again by the automatic checks on Ubuntu, and the window was
> tried on one desktop: Ubuntu 26.04 with GNOME.
> If something does not work, [tell us](#if-it-does-not-work).

## 1. Install

From the next release on, the .deb file is attached to each release on the
[GitHub page](https://github.com/Tipiweb/nanuk-sync/releases). Meanwhile, build it from a clone of the
project:

```sh
python3 tools/build_deb.py
```

This writes `nanuk-sync_<version>_all.deb` in the current folder. `dpkg-deb`, which does the work, is
already installed on Debian and Ubuntu.

Then install the package: **double-click the file** (the software center opens), or, in a terminal:

```sh
sudo apt install ./nanuk-sync_0.1.0_all.deb
```

The package brings what the window needs (GTK and WebKit) with it, and it installs the udev rule that
gives you access to the watch: nothing else to copy by hand.

## 2. First start

Open the applications menu and click **Nanuk Sync**. Nanuk opens in a window of its own. In a terminal,
`nanuk app` does the same thing; if the window parts are missing, it opens the browser instead, like
`nanuk web`.

## 3. Plug the watch in

Only one application at a time can talk to the watch. If the watch was already plugged in during the
install and is not found, unplug it and plug it back in once. Click **Sync** in the window; the first copy can take a few
minutes on a Loop 2. Leave the watch plugged in until the app says that the files are copied.

If the watch belonged to someone else, set the date you started wearing it before the first copy, so
that the earlier days are neither copied nor shown (nothing is deleted, on the watch or on the
computer):

```sh
nanuk start-date 2026-12-31
```

## 4. Your data

It stays on this computer, in `~/.local/share/nanuk-sync`, and is sent nowhere. `nanuk backup` puts it
in one backup file.

To use a folder that already holds copied data — from `uv tool install`, or from an older install:

```sh
nanuk --dir ~/my-folder app
```

The icon always opens `~/.local/share/nanuk-sync`. To make it open your folder, put a link there, as long as
`~/.local/share/nanuk-sync` does not exist yet:

```sh
ln -s ~/my-folder ~/.local/share/nanuk-sync
```

## 5. The .deb or uv tool install?

One of the two is enough: they install the same program.

| | the .deb | `uv tool install` |
|---|---|---|
| install | double-click, or `sudo apt install ./…deb` | one `uv tool install` line |
| the udev rule | installed by the package | to copy by hand, as the README shows |
| the window (`nanuk app`) | yes | only if GTK and WebKit are already installed, else the browser |
| remove | `sudo apt remove nanuk-sync` | `uv tool uninstall nanuk-sync` |

If both are installed, the one in `~/.local/bin` comes first in the `PATH`: it is the one that runs.

## 6. Update

Install the new .deb again, the same way as the first time (double-click, or
`sudo apt install ./nanuk-sync_<version>_all.deb`). Your data stays.

## 7. Remove

```sh
sudo apt remove nanuk-sync
```

or remove it from the software center. **What stays**: your data in `~/.local/share/nanuk-sync`, and
the settings backups in `~/.local/state/nanuk-sync`. Removing or purging the package never touches
them; delete those folders yourself if you no longer want them.

## If it does not work

| What you see | What to try |
|---|---|
| "no Polar watch found" | try another USB port, without a hub; check that the watch shows it is charging; unplug and plug it in again |
| "cannot open" | close the other Nanuk window or `nanuk web`, unplug and plug the watch in again |
| "system busy" | wait a minute; otherwise unplug, restart the watch and plug it in again. Never reset it to factory settings: that erases its data |

Still stuck, or everything works? Both help us:
[fill in this form](https://github.com/Tipiweb/nanuk-sync/issues/new/choose) with the model of the
computer, the model of the watch and the text shown, **without the serial number or your data**.
