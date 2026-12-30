"""Texts in the user's language.

Each language is one file in locales/, used by both the command line and the
web app. A text is found by its key; a key missing from a language is shown in
English. See docs/translating.md.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterable
from contextvars import ContextVar
from functools import cache
from importlib.resources import files

DEFAULT = "en"

# Languages whose plural rule differs from English (singular for 1 only).
# The web app gets its rules from the browser.
PLURALS = {"fr": lambda n: "one" if abs(n) < 2 else "other"}

# The web server answers each request in its own language, hence a context
# variable and not a global one.
_language: ContextVar[str] = ContextVar("language", default=DEFAULT)


def _read(code: str) -> dict:
    return json.loads(files(__package__).joinpath("locales", f"{code}.json").read_text("utf-8"))


@cache
def languages() -> dict[str, str]:
    """Return the code and own name of each language."""
    names = (f.name for f in files(__package__).joinpath("locales").iterdir())
    codes = sorted(name.removesuffix(".json") for name in names if name.endswith(".json"))
    return {code: _read(code)["language"] for code in codes}


@cache
def catalog(code: str) -> dict:
    return {**_read(DEFAULT), **_read(code)}


def match(wanted: Iterable[str]) -> str:
    """Return the first available language, from codes such as fr, fr-CA or fr_FR.UTF-8."""
    for item in wanted:
        code = re.split(r"[-_.@;]", item.strip())[0].lower()
        if code in languages():
            return code
    return DEFAULT


def system_language() -> str:
    """The language of the terminal, chosen the way gettext does."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if value := os.environ.get(name):
            if value.split(".")[0] in ("C", "POSIX"):
                return DEFAULT
            return match([*os.environ.get("LANGUAGE", "").split(":"), value])
    if sys.platform == "darwin":
        # macOS does not always set LANG: ask the system.
        from . import macos

        return match(macos.preferred_languages())
    return DEFAULT


def language() -> str:
    return _language.get()


def use(code: str) -> None:
    _language.set(code)


def number(value: int) -> str:
    return f"{value:,}".replace(",", t("thousands"))


def t(key: str, /, **values) -> str:
    """Return a text. With several plural forms, the value named n chooses one."""
    code = language()
    text = catalog(code)[key]
    if isinstance(text, dict):
        rule = PLURALS.get(code, lambda n: "one" if n == 1 else "other")
        text = text.get(rule(values["n"]), text["other"])
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m[1]]), text)
