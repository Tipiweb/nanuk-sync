# Questions with a local AI model

`nanuk ask` and the assistant of the web app's *Home* tab answer a question about the copied data in two steps. A local
model ([Ollama](https://ollama.com), on this computer) only turns the question into one to three calculations — a
measurement, a calculation, a period and sometimes a sport, each chosen from a fixed list. Nanuk Sync then computes
every figure and every judgement itself, from the copied files. The model never sees health data and never writes a word
that is shown, so it cannot invent a figure. The same choices are also menus — in the web app, and as `nanuk ask
--metric METRIC [--measure ...] [--period ...] [--sport ...]` — so everything works without any AI, and a misread
question is corrected with one click.

A general question ("how am I doing?") gives the overview: the advice, then the last 7 days against the 28 days before.
When the model picks three different measurements over the same time, the overview is shown instead. "What can you do?"
gets a fixed text, written by a person. In the web app a question can follow the one before ("and in May?"): the
question before and its calculations are then sent too, without their results.

## What is sent, and where

The model receives only: your question and the one before it, today's date, the names of the measurements,
calculations and periods (with a short French description of each), the last twelve months and the older ones that hold
data, and the names of the sports you have sessions of. Never a value, never the date
of a night, never a serial number, a place or a session name.

The model list comes from `GET http://127.0.0.1:11434/api/tags`, which contains no health data. The request
goes only to `POST http://127.0.0.1:11434/api/chat`, with `http.client` directly: no proxy, no `OLLAMA_HOST`,
no redirect; any HTTP status other than 200 is an error, and the request times out after 300 seconds. The
answer is checked again in Python: every value must be in the lists, duplicates are removed, and a damaged
answer is an error. `nanuk ask --prompt QUESTION...` prints exactly the messages that would be sent, and sends
nothing.

Only local models with completion support are listed; a model with a `remote_host`, a `remote_model` or a
`cloud` tag is refused, and the local list is checked again immediately before the chat request. Nanuk Sync
never downloads a model (run `ollama pull NAME` yourself) and keeps no question or answer on disk. Ollama is a
separate program; its own logs and settings are not controlled by Nanuk Sync.

## What can still go wrong

The model can misread a question: it may choose the wrong measurement, calculation or period. Every result is
titled by its *understood* line — for example "Sleep · average · May 2026" — so look at that line first. In the
web app the menus take the first calculation, and one click corrects it; in the terminal,
`nanuk ask --metric sleep --measure average --period 2026-05` says exactly what to compute.

Measured on 110 questions in French and English that were written without seeing the prompt, `ministral-3:8b` chose
exactly the expected calculation for 84 of them, and 95 when choices that give the same answer count too (over one day,
a total and an average are the same figure). On the very first try it was 80; three weaknesses it showed were then
corrected, so the second figures are a little flattering. Most of the others chose another period or a close
measurement: the answer always says what was computed. About one second each on a graphics card with 12 GB.

When a question compares two periods by name ("better in November than in May?"), both are shown side by side: Nanuk
Sync does not compute the difference between two periods that do not follow each other.

A result is not medical advice, a diagnosis or a treatment. Ask a qualified health professional about your own
symptoms.

## Without any AI

`nanuk ask --metric sleep` computes with the first calculation that fits the measurement, over the last 7 days;
`--measure` and `--period` choose them explicitly. `nanuk ask --models` lists the local models. When Ollama is
not running, the error says that `--metric` works without AI, and the web app hides the question field and
shows the menus alone.
