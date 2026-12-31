# Nanuk Sync on a Mac

[Français](mac.fr.md)

For someone who has never opened the Terminal. Allow ten minutes the first time.

> [!NOTE]
> Installing and looking for devices are checked on real Macs, Intel and Apple Silicon, but **no watch has been plugged
> into one yet**. If something does not work, [tell us](#if-it-does-not-work).

## 1. Install

Open the **Terminal**: ⌘ + Space, type `Terminal`, then Return. Copy the lines below into it one after the other, with Return
after each. One of the two ways is enough.

### With Homebrew

If you already use [Homebrew](https://brew.sh), on a Mac with an Apple chip, one line does it:

```sh
brew install tipiweb/tap/nanuk-sync
```

On an older Mac with an Intel chip, take the other way: Homebrew has no ready-made Python for it any more.

### Without Homebrew

The first line installs [uv](https://docs.astral.sh/uv/), a free tool that takes care of Python for you:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Close the Terminal and open it again**, then install Nanuk Sync:

```sh
uv tool install https://github.com/Tipiweb/nanuk-sync/releases/download/v0.2.0/nanuk_sync-0.2.0-py3-none-any.whl
```

## 2. Plug the watch in

If Polar FlowSync is open, quit it: only one application at a time can talk to the watch. Plug the watch in with its USB
cable, then:

```sh
nanuk info
```

You should see the name of the device, its battery and its clock.

## 3. Did the watch belong to someone else?

Do this **before the first copy**, with the date you started wearing it:

```sh
nanuk start-date 2026-12-31
```

The days before it are neither copied nor shown. Nothing is deleted from the watch. The same date can be changed in the app,
under *Settings*. The weight, height and other settings of the watch are still the other person's: check them in the same
place.

## 4. See your data

```sh
nanuk web
```

The app opens in your browser. Click **Sync**; the first copy can take a few minutes on a Loop 2. Leave the watch plugged in
until the app says that the files are copied.

Keep the Terminal window open while you look at your data. To stop: Ctrl + C in that window. Next time, `nanuk web` is
enough, and the watch does not have to be plugged in to look at what is already copied.

On a Loop 2, sleep shows when you went to bed, when you got up and the interruptions, without stages. It is estimated from
movement, and often a little too long.

## Copy without thinking about it

```sh
nanuk auto --install
```

The watch is then copied each time you plug it in. `nanuk auto --uninstall` stops that. The app and the automatic copy cannot
use the watch at the same moment: if one says that it is busy, try again a little later.

## Your data

It stays on this Mac, in `~/Library/Application Support/nanuk-sync`, and is sent nowhere. `nanuk backup` puts it in one backup
file.

To update: `brew upgrade nanuk-sync`, or the install line of the new version with uv.

To uninstall: `nanuk auto --uninstall`, then `brew uninstall nanuk-sync` or `uv tool uninstall nanuk-sync`, the way you
installed it. Your copied data stays; delete its folder if you
no longer want it.

## If it does not work

| What you see | What to try |
|---|---|
| `command not found: nanuk` or `uv` | close the Terminal and open it again |
| "no Polar watch found" | try another USB port, without a hub; check that the watch shows it is charging |
| "cannot open" | quit Polar FlowSync, stop `nanuk web` in other windows, unplug and plug in again |
| "system busy" | wait a minute; otherwise unplug, restart the watch and plug it in again. Never reset it to factory settings: that erases its data |

Still stuck, or everything works? Both help us: [fill in this form](https://github.com/Tipiweb/nanuk-sync/issues/new/choose)
with the model of the Mac, the model of the watch and the text shown, **without the serial number or your data**.
