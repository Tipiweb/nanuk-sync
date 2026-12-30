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

## Left out on purpose

- **Advice on sleep stages.** From the wrist, stages are
  [less reliable](https://pmc.ncbi.nlm.nih.gov/articles/PMC11014025/) than the time asleep. They are shown, with a
  warning.
- **The ratio of recent to long-term training load** as an injury warning: its
  [basis has been refuted](https://iris.univr.it/retrieve/e34cfb98-e922-4c2f-aab5-18583ab7e31b/Impellizzeri_What%20Role%20Do%20Chronic%20Workloads%20Play_SportMed_2021.pdf).
- **A single score of the day.** It hides what it is made of.

## Limits

- The watch does not record how long you take to fall asleep, so the share asleep looks better than in a laboratory.
- Best times over a distance count pauses, and an error in the GPS track can shorten them.
