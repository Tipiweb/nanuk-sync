# Questions with a local AI model

`nanuk ask` and the web app's *Questions* tab send a question to [Ollama](https://ollama.com) running on the same
computer. It has been tried on Linux with a real Ollama and a graphics card with 12 GB of memory: the first answer waits for the
model to load, the next ones took a few seconds.

## What is sent, and where

Nanuk Sync first builds a plain-text summary in the current language. It contains today's date, the date of the last
data, recent and usual averages, the advice sentences, up to 14 days with data, and up to 10 sessions. Days include
only known sleep, bedtime, waking time, interruptions, stages, night heart rate, variability, steps and active minutes.
Sessions include only their date, sport, duration, distance, average and maximum heart rate, and ascent. Unknown values
are left out.

The summary never includes a serial number, device name, place, coordinate, session name, birth date or weight. Session
names are not used because people often put places in them. The question itself is sent too, so do not type information
that you want to keep to yourself.

The model list comes from `GET http://127.0.0.1:11434/api/tags`, which contains no health data. The summary, question and
system instructions go only to `POST http://127.0.0.1:11434/api/chat`. The code uses `http.client` directly: it does not
use `OLLAMA_HOST`, a proxy, another host or a redirect. Any HTTP status other than 200 is an error. The request times out
after 300 seconds.

Nanuk Sync does not write questions, answers or the summary to disk. Ollama is a separate program; its own logs and
settings are not controlled by Nanuk Sync.

## Models that are refused

Only local models with completion support are listed. A model is left out when it has a non-empty `remote_host` or
`remote_model`, when its tag is `cloud` or ends in `-cloud`, or when its declared capabilities do not include
`completion`. The default is the largest local model by size.

The local list is checked again immediately before every chat request. A remote, removed or unknown model is refused and
the question is not sent. Nanuk Sync never downloads a model. To install one yourself, run `ollama pull NAME`; this
downloads several GB. If Ollama is not running, install and start it using the instructions at <https://ollama.com>.

Use `nanuk ask --models` to list the local models, `nanuk ask --model NAME QUESTION...` to choose one, and
`nanuk ask --facts` to print exactly the summary that would be sent. `--facts` sends nothing and works without Ollama.

## Limits

To stay within the model's context, the summary is kept under about 14,000 characters. The oldest days are dropped
first, then the oldest sessions, and the summary says when this happened. Ollama can silently cut off a longer prompt.

A small model makes mistakes and can state false things with confidence. In our first test, one quoted a recommendation of
10,000 steps that was nowhere in the data; Nanuk Sync pointed the figure out. It can invent a figure, misread a date or draw a
conclusion that the data does not support. Check every figure and date against the summary shown under *What the AI
received*. Nanuk Sync lists answer numbers that it cannot match to the summary or question, but this check is only a
warning aid: it can miss an invented number and can flag a harmless one.

The answer is not medical advice, a diagnosis or a treatment. The instructions tell the model to say when the facts do
not contain the answer and to suggest a doctor for a worrying or lasting symptom. Ask a qualified health professional
about your own symptoms.
