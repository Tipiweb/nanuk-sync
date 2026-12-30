# Answers: three choices, computed sentences

How [answers.py](../src/nanuk_sync/answers.py) answers a question. A person asks; a local AI model may turn the
question into three choices — a **metric**, a **measure**, a **period** — but the model never sees the health data and
never writes a word that is shown. Python computes and writes every figure and every judgement, with the rules of
[trends.py](advice.md) and report.py reused as they are. The same three choices are menus, so everything works without
any AI, and a misread question is corrected with one click.

## The choices

- **Metrics**: sleep, bedtime, wake, interruptions (awake minutes of the night), night heart rate, night heart rate
  variability, steps, active minutes, sessions, session duration, session distance, session average heart rate.
- **Measures**: judge (advice), average, total, highest, lowest, compare with before, list. Each metric offers only
  the measures that make sense: no judge for wake, session distance and session heart rate; no total for clock times
  and heart rates; no highest or lowest for the sessions count; no average for the sessions count.
- **Periods**: the last day with data, the last 7 days, the last 28 days, this year, everything, and each month that
  holds data (newest first; a month after today's is not offered, so a wrong clock creates no choice).

## Rules

- **Relative periods end on the last day with data for that metric**, not on today, because people wear the watch in
  periods. Every sentence says the dates it covers and how many nights, days or sessions were used. The last day is
  named by its date, never called "last night" or "yesterday".
- **Stale data**: when the last value is more than 7 days old, an item says how old it is — except on a calendar
  month, whose own dates say it.
- **Steps and active minutes count only on days worn at least 10 waking hours** (the rule of trends.py), and the
  answer says how many days were left out. Exception: the *highest* steps may come from a day little worn, as
  `trends.day_bests` does.
- **Unknown is not zero**: a session without a distance or a duration is left out of those calculations.
- **A period in progress ends today**: this year and the current month.
- **Averages** need one value; under 3 values an item says the average is weak. Bedtime is averaged as minutes from
  midnight, negative in the evening (the existing `trends.bedtime`), so times on either side of midnight average
  correctly. A wake time is averaged as minutes after midnight: it is after midnight, but someone can wake at 12:30,
  so no assumption is made about the hour; a wake time before midnight would skew the average.
- **The heart rate of the sessions** is averaged weighted by duration, over the sessions that have one.
- **Highest and lowest** give the value and the date of every tie, up to 3 dates. The words are longest/shortest for
  sleep, latest/earliest for a clock time, highest/lowest otherwise. For session metrics the sport is named, never
  the session name.
- **Compare with before** puts the period against the one just before it of the same length (a month against the
  previous calendar month). Everything, this year and the last day have no previous one: the last 28 days are used
  instead, and an item says so. A month in progress is compared with the same first days of the previous one. A comparison of averages needs at least 3 values on each side, otherwise an item says
  why it cannot be compared. Both averages and the difference are given; a change is never called good or bad. A
  difference smaller than the limits below is "about the same". **These limits are our choice**, not published ones:
  sleep 15 min, bedtime and wake 15 min, interruptions 5 min, night heart rate 2 bpm, night heart rate variability
  5 % of the previous average, steps 500, active minutes 5 min, session heart rate 2 bpm (our choice, like night
  heart rate). Session counts, durations and distances are exact totals: their difference is always shown.
- **List** shows one item per day or session, newest first, at most 31, and says how many were left out.
- **No data** for the metric or the period gives one item that says it, plus the months that do have data for that
  metric. Never an empty answer, never 0 for an unknown value.

## What is judged, and with which source

The judgement always uses the most recent data (the windows of trends.py). When another period was asked, an item says
that only recent data is judged, and the average of the asked period follows.

| Metric | Judged with | Source |
|---|---|---|
| sleep | duration advice + unusual sleep values | [AASM/SRS](https://pmc.ncbi.nlm.nih.gov/articles/PMC4434546/), own past |
| bedtime | regularity advice + unusual bedtimes | [regularity study](https://pmc.ncbi.nlm.nih.gov/articles/PMC10782501/), own past |
| interruptions | share-asleep advice (devices with sleep stages only) | [National Sleep Foundation](https://pubmed.ncbi.nlm.nih.gov/28346153/) |
| night heart rate, variability | recovery advice + unusual values + one sentence: there is no good value for everybody, only a comparison with your own past | [AIS guide](https://www.ais.gov.au/__data/assets/pdf_file/0013/1130260/HRV-BPG_FINAL.pdf), own past |
| steps | steps advice + unusual steps | [meta-analysis](https://pmc.ncbi.nlm.nih.gov/articles/PMC9289978/), own past |
| active, sessions, session duration | activity advice (WHO) | [WHO guidelines](https://pmc.ncbi.nlm.nih.gov/articles/PMC7719906/) |

When no advice exists for lack of data, an item says what is missing (no night, no sleep stages, no night heart rate,
no day worn long enough, not enough recent data), and
the average of the period follows when there is one.

## Deliberately not judged

- **Wake time, session distance, session heart rate**: no judge. There is no recommendation to compare them with.
- **A change is never called good or bad**, in a comparison as elsewhere.
- **Sleep stages** are not judged: from the wrist they are less reliable than the time asleep.
- **No session name, place, coordinate, serial number or device name** ever appears in a sentence; session metrics
  name the sport only.
- Nothing here is a score or a medical opinion; the limits of the measurements are those of
  [advice.md](advice.md).
