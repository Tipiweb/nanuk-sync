# Averages, records and advice

How [trends.py](../src/nanuk_sync/trends.py) reaches what it says. It compares measurements with published
recommendations or with your own past. It does not reproduce Polar's scores, and it is not medical advice.

## What counts

- **A recent average** covers the 7 days that end with the last measurement, and needs at least 3 values. For heart rate
  variability, three nights a week have been found to give
  [about the same result as seven](https://openrepository.aut.ac.nz/handle/10292/7122).
- **"Usually"** is the average of the 28 days before those, with at least 7 values.
- **A day counts for activity** if the watch was worn for at least 10 waking hours, a
  [common convention](https://pmc.ncbi.nlm.nih.gov/articles/PMC6231536/). A day in a drawer is not a day without
  walking.
- **Steps** come from the summary of the day, or from the minute-by-minute record when it holds clearly more: the
  summary starts again from zero after some restarts. Distance and calories are then unknown.
- **Sleep without stages.** Devices that do not write SLEEPRES (such as the Loop 2) record activity classes instead.
  The night is then the longest continuous rest between 18:00 and 18:00 the next day: a break under one hour does not
  end it but is not counted as sleep, a break of one hour or more ends it, and a rest counts as a night only with at
  least two hours of sleep and a few steps in the same 24 hours. An uninterrupted sleep class of more than twelve
  hours is taken as a device lying still; both limits are our conventions, not Polar's. Only sleep and interruptions
  are shown, without stages. Compared with SLEEPRES on ten nights of one watch, this sleep was about 15 to 60 minutes
  longer.

When there is not enough data, the app says so instead of guessing.

## Advice

| Topic | Rule | Based on |
|---|---|---|
| Sleep duration | 7-day average of at least 7 hours; 8 hours before 18 | [AASM and SRS consensus](https://pmc.ncbi.nlm.nih.gov/articles/PMC4434546/), [National Sleep Foundation](https://pubmed.ncbi.nlm.nih.gov/29073412/) |
| Regularity | standard deviation of bedtime over 28 days, at least 5 nights, of 60 minutes or less | regular sleep goes with [lower mortality](https://pmc.ncbi.nlm.nih.gov/articles/PMC10782501/); the 60 minutes are our choice, as there is no agreed limit |
| Share asleep | at least 85 % of the night; only for devices that record sleep stages | [National Sleep Foundation](https://pubmed.ncbi.nlm.nih.gov/28346153/) |
| Recovery | 7-day average of heart rate variability (logarithm) and of heart rate at night, against the 60 days before, at least 14 nights; a difference counts beyond half a standard deviation | [Australian Institute of Sport guide](https://www.ais.gov.au/__data/assets/pdf_file/0013/1130260/HRV-BPG_FINAL.pdf); half a standard deviation is a common convention, not a proven limit |
| Activity | 150 minutes a week, a vigorous minute counting twice; adults only | [WHO guidelines](https://pmc.ncbi.nlm.nih.gov/articles/PMC7719906/) |
| Steps | 8,000 a day on average, or else a next aim about 1,000 steps higher; adults only | [meta-analysis of 15 cohorts](https://pmc.ncbi.nlm.nih.gov/articles/PMC9289978/) |

These studies describe groups. Most show that two things go together, not that one causes the other.

## Unusual compared with your own past

`nanuk advice` and the web overview also flag individual values of five measurements: sleep, bedtime, night heart rate,
heart rate variability and steps. Active minutes are not included. The 7-day window ends on the last day with any counted
measurement. For each counted day in that window, its past is the last 60 counted values strictly before that day, no more
than 365 days old, with at least 14 values. This deliberately counts values rather than asking for 14 values in the last
60 calendar days, because the watch may be worn in periods. Every flagged value shows the first date of its past.

The past quartiles use `statistics.quantiles(..., n=4, method="inclusive")`. A value must be strictly outside
`[q1 - 1.5*IQR, q3 + 1.5*IQR]` and differ from the median by at least the smallest gap below. Each recent day has its own
past, and quartiles limit the influence of an earlier unusual value.

| Measurement | Smallest gap that matters |
|---|---|
| Sleep | 60 minutes |
| Bedtime | 60 minutes |
| Night heart rate | 5 bpm |
| Steps | 3,000 |
| Heart rate variability | 20 %, compared as `math.log(1.2)` on the logarithm |

These gaps are our choice, not limits published by Polar or established by a study. Heart rate variability is compared on
the logarithm and shown again in ms; zero and missing values are left out. Bedtime uses the existing minutes-from-midnight
representation, so times on either side of midnight compare correctly, and is shown as a clock time.

An unusual value is neither good nor bad, and this is not a medical opinion. No cause is inferred. There are five
measurements over seven days, so with 1.5 IQR some values stand out by chance alone. An old past may no longer fit the
person now, and the measurement limits described above still apply.

This differs from the **recovery advice**: that compares 7-day averages with the preceding 60 calendar days, needs at
least 3 recent and 14 earlier nights, and offers recovery suggestions. This comparison judges each recent day against its
own last 60 counted values over up to 365 days, and only reports the direction, the median, the number of values and their
first date.

## The home page sentences

The first tab is a home page (`GET /api/SERIAL/home`, computed by home.py): the last night, the heart
rate and its variability at night, the activity, the weight, the last session and the week, under one or
two plain sentences. A sentence compares the last night with the person's own past, never with a score,
and more or less is never called good or bad.

- **The past of a value** is the last 60 values of the same measurement strictly before its date, at most
  365 days old, never the value itself. The band is the 10th and 90th percentiles of that past (the band
  that holds 8 of 10 past nights, `method="inclusive"` as for the unusual values), and the usual value is
  its median. Under 14 past nights there is no band and no usual value: the sentence says how many more
  nights are needed.
- **The sleep sentence comes first, then the heart at night.** Each gives the value and says whether the
  night is within the band or longer/shorter, lower/higher than usual, with the usual value. A value
  outside the band is only called longer, shorter, lower or higher when it also differs from the median
  by at least 30 minutes (sleep) or 3 bpm (heart rate); these gaps are our choice, not published limits.
- **Each sentence follows the latest night that has its own measurement**: the last night with sleep for
  the first, the last night with a heart rate for the second, which may be an earlier night and is then
  dated. When that night is today's, the sentence names it (« cette nuit »); otherwise it gives the date,
  written as the answers write them (day, month name, year).
- **The last data** is the last day with a measurement of a day, a night or a session; a weigh-in comes
  from the scale and does not count. **When it is 3 days old or more**, a first sentence gives its date
  and invites to synchronize, and one dated sentence follows, about sleep when there is a night with sleep:
  there are never more than two. When nothing was copied at all, the sentence says so and invites to sync.

## Left out on purpose

- **Advice on sleep stages.** From the wrist, stages are
  [less reliable](https://pmc.ncbi.nlm.nih.gov/articles/PMC11014025/) than the time asleep. They are shown, with a
  warning.
- **The ratio of recent to long-term training load** as an injury warning: its
  [basis has been refuted](https://iris.univr.it/retrieve/e34cfb98-e922-4c2f-aab5-18583ab7e31b/Impellizzeri_What%20Role%20Do%20Chronic%20Workloads%20Play_SportMed_2021.pdf).
- **A stress score during the day.** By itself the watch keeps a heart rate, not the time between beats, so that climbing
  stairs would look like stress. In a [study of 781 students](https://doi.org/10.1037/abn0001013), the stress score of a
  watch had only a weak link with the stress they reported. The night value *Nervous balance* comes from the watch and is
  shown in the Sleep tab with its other possible causes.
- **A single score of the day.** It hides what it is made of.

## Limits

- The watch does not record how long you take to fall asleep, so the share asleep looks better than in a laboratory.
- Best times over a distance count pauses, and an error in the GPS track can shorten them.
