# Answers: a few choices, computed sentences

How [answers.py](../src/nanuk_sync/answers.py) answers a question. A person asks; a local AI model may turn the question
into choices — a **metric**, a **measure**, a **period** and sometimes a **sport** — but the model never sees the health
data and never writes a word that is shown. Python computes and writes every figure and every judgement, with the rules
of [trends.py](advice.md) and report.py reused as they are. The same choices are menus, so everything works without any
AI, and a misread question is corrected with one click.

## The choices

- **Metrics**: sleep, bedtime, wake, interruptions (awake minutes of the night), night heart rate, night heart rate
  variability, steps, active minutes, sessions, session duration, session distance, session average heart rate, deep
  sleep, REM sleep, breathing at night, distance walked, calories for the whole day, weight, and an overview.
- **Measures**: judge (advice), average, total, highest, lowest, compare with before, list, by weekday, and after
  sport. Each metric offers only the measures that make sense. Wake, session distance, session heart rate, deep, REM,
  breathing, distance, calories and weight have no judge; overview has only judge. Clock times and heart rates have no
  total; the sessions count has no average, highest or lowest.
- **Periods**: the last day with data, yesterday, the last 7 days, the previous 7 days, the last 28 days, the last 90
  days, this year, everything, and each month that holds data (newest first; a month after today's is not offered, so
  a wrong clock creates no choice).

## Rules for values and periods

- **Relative periods end on the last day with data for that metric**, not on today, because people wear the watch in
  periods. The previous 7 days are the seven days just before that window. Every sentence says the dates it covers and
  how many nights, days, sessions or weigh-ins were used. **Yesterday is the exception**: it is the calendar day before
  today, whether or not data exists.
- **Stale data**: when the last value is more than 7 days old, an item says how old it is — except on a calendar
  month, whose own dates say it.
- **Steps, active minutes, distance and calories count only on days worn at least 10 waking hours** (the rule of
  trends.py), and the answer says how many days were left out. Exception: the *highest* steps may come from a day
  little worn, as `trends.day_bests` does. Calories include rest, as recorded for the whole day.
- **Unknown is not zero**: a session without a distance or a duration is left out of those calculations.
- **A period in progress ends today**: this year and the current month.
- **One day is not called an average**: when a one-day period has exactly one value, average and total give the value
  and coverage without "on average" or the weak-average note. The sessions count keeps "1 in total".
- **A total over several nights or days** is followed by the average.
- **Averages** otherwise need one value; under 3 values an item says the average is weak. Bedtime is averaged as
  minutes from midnight, negative in the evening (the existing `trends.bedtime`), so times on either side of midnight
  average correctly. A wake time is averaged as minutes after midnight: it is after midnight, but someone can wake at
  12:30, so no assumption is made about the hour; a wake time before midnight would skew the average.
- **The heart rate of the sessions** is averaged weighted by duration, over the sessions that have one.
- **Highest and lowest** give the value and the date of every tie, up to 3 dates. The words are longest/shortest for
  sleep, latest/earliest for a clock time, highest/lowest otherwise. For session metrics the sport is named, never
  the session name.
- **Compare with before** puts the period against the one just before it of the same length (a month against the
  previous calendar month). This works for the previous 7 days and the last 90 days too. Everything, this year, the
  last day and yesterday have no previous one: the last 28 days are used instead, and an item says so. A month in
  progress is compared with the same first days of the previous one. A comparison of averages needs at least 3 values
  on each side, except weight, which needs only one. Both averages and the difference are given; a change is never
  called good or bad. A difference smaller than the limits below is "about the same". **These limits are our choice**,
  not published ones: sleep 15 min, bedtime and wake 15 min, interruptions 5 min, night heart rate 2 bpm, night heart
  rate variability 5 % of the previous average, steps 500, active minutes 5 min, session heart rate 2 bpm, deep and REM
  10 min, breathing 0.5 breaths/min, distance 0.3 km, calories 50 kcal, weight 0.5 kg. Breathing and weight keep one
  decimal in the difference; distance uses two decimals in km. Session counts, durations and distances are exact
  totals: their difference is always shown.
- **List** shows one item per day, session or weigh-in, newest first, at most 31, and says how many were left out.
- **No data** for the metric or the period gives one item that says it, plus the months that do have data for that
  metric. Never an empty answer, never 0 for an unknown value. With no weigh-in at all, weight also says that a Polar
  Balance scale can be used from the weight widget of the home page.
- **Weight** comes from `weight.read()`. Only the last weigh-in of each day counts, and values show one decimal. Weight
  is never judged.

## By weekday and after sport

- **By weekday** gives one average per weekday, Monday first, for sleep, bedtime, wake, interruptions, night heart
  rate and variability, deep, REM, breathing, steps, active minutes, distance and calories. A weekday needs at least
  2 values to be shown. When at least 5 weekdays have 2 values, a sentence names the highest and lowest averages.
  Another compares Saturday and Sunday with Monday to Friday through the same difference rule. Night metrics also say
  that a night belongs to the day it ends. Fewer than 2 eligible weekdays gives a not-enough-data sentence.
- **Sessions by weekday** gives the number of sessions on each weekday that has at least one, without a weekend
  comparison. Fewer than 2 weekdays with
  a session gives a not-enough-data sentence.
- For both weekday answers and after sport, **a period covering fewer than 28 days is replaced by everything**, and an
  item says so.
- **After sport** compares nights ending the day after a session day with the other nights, for sleep, bedtime,
  interruptions, night heart rate and variability, deep, REM and breathing. It needs at least 5 nights on each side,
  otherwise it says how many there are. With a sport, only the days with a session of that sport are "after sport". The
  answer gives both averages, both counts and their difference, then says that a difference can come from chance or
  from something other than sport.

## Overview

Overview ignores the asked period and measure: it always uses **judge** and **last_7_days**. Its items are in this
order:

1. every `trends.advice(root, days)` item, with its level, text and source;
2. one line for each of sleep, night heart rate, night heart rate variability, steps and active minutes that has at
   least 3 values in its last 7 days with data and at least 7 in the 28 days before, using `trends.averages()` and the
   same difference rule; with less data, the last value and its date when it is in the last 7 days;
3. the count and total time of sessions in the last 7 days, when there is one;
4. the last weigh-in and its date, when there is one.

For the session line and the result's `count`, the last 7 days end on the latest day with any data across days,
sessions and weigh-ins. `count` is the number of distinct days with any data in that window. When the watch has
nothing for more than 7 days, the first item says how old the last value is, even after a new weigh-in. With no data at
all, overview has one no-data item.

## One sport

`calculate()` accepts an optional sport name exactly as stored in `Session.sport`. For the four session metrics, only
sessions of that sport count, and for the **after sport** measure it chooses the days; otherwise the argument is
ignored. An unknown sport raises `ValueError(t("error.request"))`. Every result has a `sport` key, with the name or
`None`. The understood line names the sport, for example "Sessions (Running) · total · May 2026". Judge with a sport
yields to the next supported measure (total or average), because the advice counts every activity. `sports(sessions)`
lists sports with data, most sessions first, then by name.

## What is judged, and with which source

The judgement always uses the most recent data (the windows of trends.py). When another period was asked, an item says
that only recent data is judged, and the average of the asked period follows.

For **judge on the last day or yesterday**, sleep, bedtime, interruptions, night heart rate and variability, steps and
active minutes first compare that day with the average of the 28 calendar days before it, when at least 7 of those days
have a value. The recent-only sentence and the existing judgement follow, without the value a second time. With fewer
than 7 earlier values, nothing changes. If yesterday has no value, the existing no-data path is kept.

| Metric | Judged with | Source |
|---|---|---|
| sleep | duration advice + unusual sleep values | [AASM/SRS](https://pmc.ncbi.nlm.nih.gov/articles/PMC4434546/), own past |
| bedtime | regularity advice + unusual bedtimes | [regularity study](https://pmc.ncbi.nlm.nih.gov/articles/PMC10782501/), own past |
| interruptions | share-asleep advice (devices with sleep stages only) | [National Sleep Foundation](https://pubmed.ncbi.nlm.nih.gov/28346153/) |
| night heart rate, variability | recovery advice + unusual values + one sentence: there is no good value for everybody, only a comparison with your own past | [AIS guide](https://www.ais.gov.au/__data/assets/pdf_file/0013/1130260/HRV-BPG_FINAL.pdf), own past |
| steps | steps advice + unusual steps | [meta-analysis](https://pmc.ncbi.nlm.nih.gov/articles/PMC9289978/), own past |
| active, sessions, session duration | activity advice (WHO) | [WHO guidelines](https://pmc.ncbi.nlm.nih.gov/articles/PMC7719906/) |

When no advice exists for lack of data, an item says what is missing (no night, no sleep stages, no night heart rate,
no day worn long enough, not enough recent data), and the average of the period follows when there is one.

## Deliberately not judged

- **Wake time, session distance, session heart rate, deep, REM, breathing, distance, calories and weight**: no judge.
  There is no recommendation reused here to compare them with. Sleep stages are estimates from the wrist and are less
  reliable than the time asleep.
- **A change is never called good or bad**, in a comparison as elsewhere. An after-sport
  difference is not called an effect of sport.
- **No session name, place, coordinate, serial number or device name** ever appears in a sentence; session metrics
  name the sport only.
- Nothing here is a score or a medical opinion; the limits of the measurements are those of
  [advice.md](advice.md).
