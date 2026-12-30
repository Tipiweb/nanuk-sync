# Heart rate over the day

`nanuk heart` and the first card of the *Activity* tab show the heart rate of one day, from what the watch measures by
itself, outside training sessions too.

```
nanuk heart                       # the last day with at least an hour of measurements
nanuk heart 2026-12-01
nanuk heart 2026-12-01 --expected # with the optional model below
```

## What is shown

- The day is cut into 5-minute slots, each with the **median** of what is known in it. A short peak is therefore smoothed.
- The heart rates written by the watch come first. Intervals between beats only fill the slots without any, when there are
  at least 20 of them. Those the watch marks as taken while moving are left out: against its own heart rates, they read about
  6 bpm too high.
- A slot without measurements stays empty. One missing slot is bridged by the line, a longer gap is not.
- The days before the [start date](../README.md) are not shown, and not given to the model.

Checked on one Grit X Pro: on five nights, the average of these values is within 3 bpm of the night heart rate in the
watch's own summary. How complete a day is depends on the watch's settings and on how it is worn. A Loop 2 we looked at had no
such files. The [file format](protocol.md) is ours to guess: Polar does not document it.

## The expected range (optional)

[Timestral](https://github.com/mistralai/timestral) is an open model from Mistral AI that continues a series of numbers. Hour
after hour, it gets the 7 days before that hour, never the hour itself, and gives the range where 80 % of the values should
be. The page draws this range behind the measured line.

**What it is worth.** We hid known hours and nights of one watch, and compared the forecasts with simple rules:

- For the next hour of heart rate (163 hours on 12 days), its average error was about 8 % smaller than that of the best of
  five simple rules, and 82 % of the values were inside the 80 % range.
- For the length of a night, the bedtime, the night heart rate and its variability (13 nights), it was **not** clearly better
  than a median of the earlier nights. Nanuk Sync therefore does not use it for nights.

One watch and one person: this is a curiosity, not a proof. Two values in ten are normally outside, often because of plain
movement. A value outside is not an alarm, a value inside says nothing about health, and this is not medical advice.

### Installing it

Nanuk Sync never installs or downloads it. It lives in a directory of its own, with [uv](https://docs.astral.sh/uv/), and takes
about 1 GB, mostly PyTorch. No graphics card is needed.

```
uv venv --python 3.12 ~/.local/share/nanuk-timestral/venv
uv pip install --python ~/.local/share/nanuk-timestral/venv/bin/python --index-url https://download.pytorch.org/whl/cpu torch
uv pip install --python ~/.local/share/nanuk-timestral/venv/bin/python "git+https://github.com/mistralai/timestral.git@a534bdbd244d64f3d9d743f46c7bf6fc330ed4ff"
~/.local/share/nanuk-timestral/venv/bin/hf download mistralai/Timestral-28M config.json model.safetensors --local-dir ~/.local/share/nanuk-timestral/model
```

On a Mac, leave out `--index-url https://download.pytorch.org/whl/cpu`. This was only tried on Linux.

Set `NANUK_TIMESTRAL` to use another directory. To remove it, delete the directory. The code is under the Apache 2.0 licence;
the model has its own [modified MIT licence](https://huggingface.co/mistralai/Timestral-28M/blob/main/LICENSE), which excludes
companies above a certain revenue.

### Where the data goes

Nanuk Sync starts that separate Python on this computer, sends it the heart rates of the 5-minute slots without any date, name or
serial number, and reads the range back. The model is loaded from its directory with network access to its download site turned
off. Nothing is kept.
