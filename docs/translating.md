# Translating

All texts are in `src/nanuk_sync/locales/`, one JSON file per language. The command line and the web app share them.

## Add a language

1. Copy `en.json` to the code of your language, for example `de.json`.
2. Set `language` to the name of the language in that language: `Deutsch`.
3. Translate the values. Keep the keys, their order, and the names in braces such as `{n}`.
4. If your language does not use the singular for exactly 1, as in English, add its rule to `PLURALS` in
   `src/nanuk_sync/i18n.py`.
5. Run the tests. They tell you which texts are missing or do not match.

The language then appears in the menu of the web app and in `nanuk --lang`; there is nothing else to register. To see
it, run `python3 tools/demo.py`.

## Plurals

A text that depends on a number has several forms:

```json
"web.gap_days": { "one": "{n} day", "other": "{n} days" }
```

The forms are the [CLDR categories](https://cldr.unicode.org/index/cldr-spec/plural-rules): `zero`, `one`, `two`, `few`,
`many` and `other`. Only `other` is required.

## What is not translated

- names of commands, options and settings, values such as `weekdays`, and CSV headers, because scripts rely on them
- names of sports, which come from the watch in the chosen language, or in English
- a few messages of Python's own argument parser
