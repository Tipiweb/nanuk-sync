# Tested watches

[Français](watches.fr.md)

Two devices have been tried for real, one of each. For every other model we only have a guess, and
[your report](#report-your-watch) can replace it with a fact, whether it works or not.

| Device | USB | State |
|---|---|---|
| Grit X Pro | serial | **works**, on one watch |
| Loop 2 | HID | **works**, on one band |
| Other recent watches (Vantage, Ignite, Pacer...) | probably serial | nobody has tried |
| Other older devices (Loop, M200, M400, M430, V800...) | probably HID | nobody has tried |

Both were tried in December 2026, on Linux. On a Mac, looking for devices is checked on real computers, but no watch has been
plugged in yet.

## What was checked

*Tested* means done on the real device, with the result looked at. *Not there* means that the one we tried had no such data.

| | Grit X Pro | Loop 2 |
|---|---|---|
| Name it gives itself | `Polar INW3N_V2` | `Polar Loop 2` |
| Copy over USB | tested; under a minute the first time | tested; a few minutes the first time |
| Copy over Bluetooth (Linux) | tested, experimental | not tried |
| Steps and activity | tested | tested |
| Sleep | tested, with its stages | tested, [estimated without stages](#sleep-without-stages) |
| Training sessions, GPX and TCX export | tested | not there |
| Night heart rate, variability and breathing | tested | not there |
| Heart rate over the day | tested | not there |
| Set the clock | tested | tested |
| Change the alarm time | tested, seen on the screen | tested, read back from the band |
| Other settings | 23 settings in all; the others only written back unchanged | 13 settings in all; the others not changed one by one |
| Import a GPX route | tested once, seen on the screen; [experimental](../README.md#routes) | does not apply |

The Polar Balance scale is separate: see [weight.md](weight.md).

### Sleep without stages

Some devices, such as the Loop 2, do not write the watch's own sleep summary. Nanuk then estimates sleep from the activity
classes: bedtime, waking time and interruptions, without stages. Compared with the summary on ten nights of one watch, the
estimate was about 15 to 60 minutes longer.

## Try yours

These commands only read. `--no-clock` keeps the copy from setting the clock of the watch:

```sh
nanuk info
nanuk ls /
nanuk sync --no-clock
```

Then open `nanuk web` and compare a night, a day of steps and a session with what the watch or Polar Flow shows. The *Sync*
button of the page sets the clock when it is off.

Changing settings on a model that nobody has tried is at your own risk. Start with the alarm time, and look at the
screen of the watch.

## Report your watch

**[Fill in the device report](https://github.com/Tipiweb/nanuk-sync/issues/new?template=device.yml)**, in English or French. "Nothing
happens" is a useful report too.

Remove the serial number from what you paste, and **never attach files from your watch**: they hold health data and places.
