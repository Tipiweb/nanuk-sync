# Contributing

Issues and pull requests are welcome in English or French. For a large change, please open an issue first.

**Never attach files copied from a watch, nor GPX or TCX exports.** They hold health data and the places you start from.
Remove serial numbers from what you paste.

## Try it without a watch

```sh
python3 tools/demo.py
```

This opens the web app with two simulated devices and invented data. Nothing real is read or written.
`--window` opens it as `nanuk app` does (Linux, with the packages named in `packaging/control`): try a download, a link and
a restart by hand after a change to `window.py`, because the automatic tests have no screen.

## The online demo

Build it with `python3 tools/build_demo.py --output site` and look at it with `python3 -m http.server -d site`: the demo
above as static files, whose requests `tools/demo_site/demo.js` answers from the stored files. GitHub rebuilds and publishes
it on each push and each day (`.github/workflows/demo.yml`).

## Run the checks

```sh
PYTHONPATH=src python3 -m unittest discover tests
pipx run ruff==0.17.8 check .
pipx run ruff==0.17.8 format .
```

The tests simulate a watch (`tests/fake.py`) and need no hardware. GitHub runs the same checks on every pull request.

To run the program from the source tree: `PYTHONPATH=src python3 -m nanuk_sync --help`.

## Translate

One file per language: see [docs/translating.md](docs/translating.md).

## Report another device

Use the *Device report* form. The output of `nanuk info` and `nanuk ls /`, without the serial number, is enough to
start.

## Change the code

Using a coding agent is fine: give it [AGENTS.md](AGENTS.md), and check its work yourself before you open a pull request.

[docs/architecture.md](docs/architecture.md) shows where things are. A few rules keep the project safe and small:

- **No dependencies** at run time: only Python's standard library, and no external resource in the web app.
- **Writing to a watch** goes through `settings.write_checked()`, `Watch.set_clock()` or `routes.add_route()`. A new writable file or query
  needs a test on a real device, described in the pull request.
- **Unknown fields are kept.** Never rebuild a file from the fields we know.
- **Texts** shown to people come from `locales/`, never from the code.
- **Other projects:** facts about the protocol can be reused, but not code whose license is not compatible with MIT.
