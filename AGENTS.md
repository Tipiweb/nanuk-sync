# Guidelines for coding agents

For Claude Code, Mistral Vibe and others, and for the people who steer them. [CONTRIBUTING.md](CONTRIBUTING.md) applies to
everyone; this page adds what agents have got wrong here.

## Never

- Read, copy or quote real watch data, serial numbers, places or names. Tests and examples use invented data only.
- Talk to a connected watch, or write to one, without a person who asked for it and is there to look at it.
- Send a notification or a query to a device to see what happens: some of them erase it.
- Add a dependency, an external resource in the web app, or cryptography of our own.
- Say that something works when it was not run. Write "not run" or "not tried on a real device" instead.

## Before you write

- Read the module you change, its tests and [docs/protocol.md](docs/protocol.md).
- Separate what was seen on a device from what you suppose. If a rule in the request leads to an absurd result, say so:
  the request can be wrong. One wrong sentence about activity classes once gave a band in a drawer months of sleep.

## While you write

- Keep the change as small as the need. No option, layer or file that nobody asked for.
- **Reading is generous:** one damaged file must not hide the others. **Writing is strict:** note a path before you write
  it, read it back, and name what could not be undone.
- An error never shows data that the person chose to hide, and never replaces a file.
- Think of the awkward input: an empty file, a clock set to 1970 or 2100, files that overlap or stop a minute early, a loop
  whose start is its end, two devices at once, a device unplugged in the middle.
- Texts go in `locales/en.json` and `locales/fr.json`, same keys, same order, in the words that the watch itself uses.
  French says "vous".
- A health figure comes with its limits. If the device measures it badly, say so or leave it out.

## Tests

- Test the behaviour that a person sees, with data shaped like real files. A simulated device that is kinder than the real
  one proves nothing.
- Each corrected bug gets a test that fails without the correction.
- Do not name a helper `run`, `id` or `debug` in a `TestCase`: it replaces a method of unittest.

## Before you hand over

Run the checks in [CONTRIBUTING.md](CONTRIBUTING.md). If you cannot, say it first, not last. Then give, in a few lines: what
changed, what was run with its result, what was not checked, and what you doubt.

## Reviewing an agent's work

- Run it before reading its summary. Passing tests that the same agent wrote are a start, not a proof.
- Compare with real data on your own computer, and never put that data in a prompt, a commit or an issue.
- Look for what is missing: the untested case, the claim without a source, the document that still says the opposite.
