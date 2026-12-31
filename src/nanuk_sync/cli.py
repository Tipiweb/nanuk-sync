"""Command line interface."""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

from . import (
    __version__,
    answers,
    ask,
    backup,
    bluetooth,
    data,
    encryption,
    heart,
    i18n,
    report,
    routes,
    scale,
    settings,
    trends,
    weight,
    wire,
)
from .device import DeviceError, Port, Watch, find_ports
from .export import FORMATS
from .i18n import t
from .sync import pull

CLOCK_TOLERANCE = 2  # seconds


def default_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    if not base:
        if sys.platform == "darwin":
            from . import macos

            base = macos.application_support()
        else:
            base = Path.home() / ".local/share"
    return Path(base) / "nanuk-sync"


def choose_port(device: str | None = None, over_bluetooth: bool = False) -> Port:
    """Find the only connected device, or the one with this serial or path."""
    found = bluetooth.find_ports() if over_bluetooth else find_ports()
    ports = [p for p in found if device in (None, p.serial, p.path)]
    if not ports:
        if over_bluetooth:
            raise DeviceError(t("error.no_bluetooth_device"))
        raise DeviceError(t("error.device_not_connected", device=device) if device else t("error.no_device"))
    if len(ports) > 1:
        choices = ", ".join(f"{p.serial} ({p.product})" for p in ports)
        raise DeviceError(t("error.several_devices", choices=choices))
    return ports[0]


def open_watch(port: Port) -> Watch:
    return Watch(port.path, port.hid, bluetooth=port.bluetooth)


def copied_dir(args) -> Path:
    """The local copy to read: the only one, or the one asked for."""
    found = data.devices(args.dir)
    if args.device:
        if args.device not in found:
            raise DeviceError(t("error.no_copy", device=args.device, directory=args.dir))
        return args.dir / args.device
    if not found:
        raise DeviceError(t("error.nothing_copied", directory=args.dir))
    if len(found) > 1:
        choices = ", ".join(f"{serial} ({name})" for serial, name in found.items())
        raise DeviceError(t("error.several_copies", choices=choices))
    return args.dir / next(iter(found))


def fix_clock(watch: Watch, now: datetime | None = None) -> tuple[float, bool]:
    """Set the clock if it is off.

    Return (the real drift in seconds, whether only the time zone differed)."""
    clock = watch.clock()  # first: a busy watch can take seconds to answer
    now = now or datetime.now().astimezone()
    drift = (clock - now).total_seconds()  # real time, not wall time
    zone = clock.utcoffset() != now.utcoffset()
    if abs(drift) > CLOCK_TOLERANCE or zone:
        watch.set_clock(now)
    return drift, zone and abs(drift) <= CLOCK_TOLERANCE


def _duration(value: float) -> str:
    minutes, seconds = divmod(round(value), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


def cmd_info(args) -> None:
    ports = [choose_port(args.device)] if args.device else find_ports() or [choose_port()]
    for port in ports:
        print(t("cli.device", product=port.product, serial=port.serial, path=port.path))
        with open_watch(port) as watch:
            free, total = watch.disk()
            storage = t("cli.storage_value", free=f"{free / 1e6:.1f}", total=f"{total / 1e6:.1f}")
            print(f"  {t('cli.battery'):9} {watch.battery()} %")
            print(f"  {t('cli.clock'):9} {watch.clock():%Y-%m-%d %H:%M:%S %z}")
            print(f"  {t('cli.storage'):9} {storage}")


def clock_text(drift: float, zone_only: bool) -> str:
    """What fix_clock found, in one line."""
    return t("cli.zone_checked") if zone_only else t("cli.clock_checked", drift=f"{drift:+.0f}")


def sync_port(
    port: Port,
    directory: Path,
    everything: bool = False,
    clock: bool = True,
    progress=lambda path, share: None,
    copied=lambda report, target: None,
):
    """Copy one connected device and set its clock if it is off: the work of `nanuk sync`.

    `copied` is called with the report and the target directory once the copy
    is done, before the clock is checked. Return the report, the result of
    fix_clock (None when the clock was not checked) and the target directory.
    Over Bluetooth, which only reads, the clock is left alone.
    """
    target = data.device_dir(directory, port.serial)
    with open_watch(port) as watch:
        report = pull(watch, target, everything, progress, quick=port.bluetooth)
        copied(report, target)
        checked = fix_clock(watch) if clock and not port.bluetooth else None
    return report, checked, target


def cmd_sync(args) -> None:
    show = sys.stderr.isatty()

    def progress(path: str, share: float | None) -> None:
        if show:
            done = "" if share is None else f"{int(share * 100):3} % "
            print(f"\r\033[K{done}{path}", end="", file=sys.stderr, flush=True)

    def copied(report, target: Path) -> None:
        # Said before the clock is checked: a clock failure must not hide the copy.
        if show:
            print("\r\033[K", end="", file=sys.stderr)
        print(t("cli.copied", n=len(report.copied), unchanged=report.unchanged, directory=target))
        if report.refused:
            print(t("cli.refused", n=len(report.refused)))

    port = choose_port(args.device, args.bluetooth)
    try:
        _, clock, _ = sync_port(port, args.dir, args.all, not args.no_clock, progress, copied)
    finally:
        if show:  # an error must not follow the name of a file on its line
            print("\r\033[K", end="", file=sys.stderr)
    if clock:
        print(clock_text(*clock))


def cmd_auto(args) -> None:
    from . import auto

    if args.install:
        # The service has another environment (no XDG_DATA_HOME), so the folder is always written.
        auto.install(args.dir, args.device)
    elif args.uninstall:
        auto.uninstall()
    else:
        auto.run(args.dir, args.device)


def cmd_sessions(args) -> None:
    for s in data.sessions(copied_dir(args), i18n.language()):
        print(
            f"{s.id}  {s.start:%Y-%m-%d %H:%M}  {_duration(s.duration):>8}  "
            f"{s.distance / 1000:6.2f} km  {s.hr_avg or '-':>3} bpm  {s.name or s.sport}"
        )


def cmd_export(args) -> None:
    lang = i18n.language()
    found = data.sessions(copied_dir(args), lang)
    if args.session:
        unknown = set(args.session) - {s.id for s in found}
        if unknown:
            raise settings.SettingError(t("error.unknown_session", ids=", ".join(sorted(unknown))))
        found = [s for s in found if s.id in args.session]
    args.output.mkdir(parents=True, exist_ok=True)
    for session in found:
        target = args.output / f"{session.id}.{args.format}"
        target.write_bytes(FORMATS[args.format](session, data.exercises(session, lang)))
        print(target)


def cmd_days(args) -> None:
    names = [name for name in data.Day.__dataclass_fields__]
    writer = csv.writer(sys.stdout)
    writer.writerow(names)
    for day in data.days(copied_dir(args)):
        writer.writerow(getattr(day, name) for name in names)


def cmd_heart(args) -> None:
    known = heart.slots(copied_dir(args))
    days = heart.days(known)
    if not days:
        raise ValueError(t("error.heart_none"))
    # Without a date: the last day with at least an hour of measurements.
    last = next((d["date"] for d in days if d["known"] >= heart.HOUR), days[0]["date"])
    wanted = data.parse_start(args.day or last)
    found = heart.day(known, wanted)
    if not found["known"]:
        shown = ", ".join(d["date"] for d in days[:5])
        raise ValueError(t("error.heart_no_day", day=wanted.isoformat(), days=shown))
    expected = heart.expected(known, wanted) if args.expected else None
    print(t("web.heart_title", day=wanted.isoformat()))
    for hour in range(24):
        part = slice(hour * heart.HOUR, (hour + 1) * heart.HOUR)
        values = [v for v in found["values"][part] if v is not None]
        if not values:
            continue
        line = f"{hour:02d}:00  {t('web.heart_range', low=min(values), high=max(values))}"
        if expected and expected["low"][part.start] is not None:
            line += "  " + t(
                "web.heart_hour_expected", low=min(expected["low"][part]), high=max(expected["high"][part])
            )
        print(line)
    low, high = found["low"], found["high"]
    print(t("web.heart_extremes", low=low["value"], low_time=low["time"], high=high["value"], high_time=high["time"]))
    print(t("web.heart_known", hours=f"{found['known'] / heart.HOUR:.0f}"))
    if expected:
        if expected["compared"]:
            print(t("web.heart_inside", n=expected["inside"], compared=expected["compared"]))
        else:
            print(t("web.heart_not_enough"))


def cmd_weight(args) -> None:
    """List the last weigh-ins, take one with the scale, or remove one."""
    root = copied_dir(args)
    if args.remove is not None:
        if weight.remove(root, args.remove):
            print(t("cli.weight.removed", id=args.remove))
        else:
            raise ValueError(t("error.weight_unknown", id=args.remove))
        return
    if args.weigh:
        print(t("cli.weight.waiting"), file=sys.stderr, flush=True)
        kg = scale.weigh(120)
        if kg is None:
            raise ValueError(t("error.weight_nobody"))
        stamp = weight.add(root, datetime.now(), kg)
        print(t("cli.weight.saved", kg=f"{kg:.1f}", id=stamp))
        return
    found = weight.read(root)
    if not found:
        print(t("cli.weight.none"))
        return
    lines = []
    previous = None
    for w in found:
        difference = "" if previous is None else _signed_kg(w["kg"] - previous)
        lines.append(f"{w['id']}  {w['time'][:10]} {w['time'][11:16]}  {w['kg']:5.1f} kg  {difference}".rstrip())
        previous = w["kg"]
    print("\n".join(lines[-30:]))


def start_dir(args) -> Path:
    """The device folder of the start date: the connected watch, or the local copy."""
    ports = [p for p in find_ports() if args.device in (None, p.serial, p.path)]
    if len(ports) == 1:
        return data.device_dir(args.dir, ports[0].serial)
    return copied_dir(args)


def cmd_start_date(args) -> None:
    if args.clear and args.day is not None:
        raise ValueError(t("error.request"))
    day = data.parse_start(args.day) if args.day is not None else None
    root = start_dir(args)
    if args.clear:
        data.set_start_date(root, None)
        print(t("cli.start_cleared", directory=root))
    elif day:
        data.set_start_date(root, day)
        print(t("cli.start_set", day=day.isoformat(), directory=root))
    else:
        found = data.start_date(root)
        if found:
            print(t("cli.start_shown", day=found.isoformat(), directory=root))
        else:
            print(t("cli.start_none", directory=root))


def cmd_advice(args) -> None:
    root = copied_dir(args)
    days = data.days(root)
    found = trends.advice(root, days)
    if old := trends.stale(days, date.today()):
        print(t("web.stale", n=old))
    for a in found:
        print(f"{'!' if a.level == 'watch' else '-'} {a.text}")
        if a.source:
            print(f"  {a.source}")
    unusual = trends.unusual_view(days)
    messages = [item["text"] for item in unusual["items"]]
    if unusual["none"]:
        messages.append(unusual["none"])
    messages += [entry["text"] for entry in unusual["few"]]
    if messages:
        print(unusual["title"])
        for text in messages:
            print(f"- {text}")
        print(f"  {unusual['note']}")
    if not found and not messages:
        print(t("cli.no_advice"))


def _print_calculation(result: dict) -> None:
    """One calculation: the understood line, then the items as `nanuk advice` prints them."""
    print(result["understood"])
    for item in result["items"]:
        print(f"{'!' if item['level'] == 'watch' else '-'} {item['text']}")
        if item["source"]:
            print(f"  {item['source']}")


def _ask_months(root: Path) -> list[str]:
    """The months that hold data, newest first: the only months the model may name."""
    ids = answers.periods(data.days(root), data.sessions(root, i18n.language()), date.today())
    return [period for period in ids if period not in answers.PERIODS]


def cmd_ask(args) -> None:
    if args.models:
        found = ask.models()
        if not found:
            raise ask.AskError(t("error.ask_no_model"))
        for model in found:
            print(t("cli.ask.model_line", name=model["name"], size=f"{model['size'] / 1e9:.1f}"))
        return
    root = copied_dir(args)
    if any(choice is not None for choice in (args.metric, args.measure, args.period, args.sport)):
        # Without any AI: the person chooses the calculation.
        if args.metric is None or args.question or args.model or args.prompt:
            raise ValueError(t("error.request"))
        if args.metric not in answers.METRICS:
            raise ValueError(t("error.request"))
        measure = args.measure or answers.supported(args.metric)[0]
        if measure not in answers.MEASURES:
            raise ValueError(t("error.request"))
        _print_calculation(
            answers.calculate(root, args.metric, measure, args.period or "last_7_days", sport=args.sport)
        )
        return
    question = " ".join(args.question)
    months = _ask_months(root)
    sports = answers.sports(data.sessions(root, i18n.language()))
    if args.prompt:
        print(ask.prompt(question, months, sports))
        return
    print(t("cli.ask.thinking"), file=sys.stderr, flush=True)
    result = ask.understand(question, months, args.model, sports)
    for calculation in result["calculations"]:
        _print_calculation(answers.calculate(root, **calculation))
    if result["help"]:
        print(t("web.ask.help"))
    elif not result["calculations"]:
        print(t("cli.ask.not_measured", metrics=", ".join(answers.labels()["metrics"].values())))
    print(t("cli.ask.model_used", model=result["model"]))
    print(t("cli.ask.computed"))


def cmd_records(args) -> None:
    root = copied_dir(args)
    found = trends.records(root, data.days(root), i18n.language())
    lines = []
    for sport, kept in found["sports"].items():
        best = kept["best"]
        lines += [(sport, t("web.longest_distance"), f"{b['value'] / 1000:.2f} km", b) for b in _only(best, "distance")]
        lines += [(sport, t("web.longest_duration"), _duration(b["value"]), b) for b in _only(best, "duration")]
        lines += [(sport, t("web.highest_ascent"), f"{b['value']:.0f} m", b) for b in _only(best, "ascent")]
        for meters, b in sorted(kept["efforts"].items()):
            name = t("web.fastest", distance=f"{meters / 1000:g} km")
            lines.append((sport, name, _duration(b["value"]), b))
    lines += [("", t("web.most_steps"), i18n.number(b["value"]), b) for b in _only(found["days"], "steps")]
    lines += [("", t("web.longest_night"), _duration(b["value"] * 60)[:-3], b) for b in _only(found["days"], "sleep")]
    for sport, name, value, b in lines:
        print(f"{b['date']}  {value:>9}  {name}{f' ({sport})' if sport else ''}")


def _only(found: dict, name: str) -> list[dict]:
    return [found[name]] if name in found else []


def _round(value: float) -> int:
    """Round half up, as the web app's Math.round does, so that both show the same figure."""
    return math.floor(value + 0.5)


def _hm(minutes: float) -> str:
    whole = _round(minutes)
    return f"{whole // 60} h {whole % 60:02d}"


def _hhmm(minutes: float) -> str:
    """Minutes from midnight, negative in the evening, as a clock time."""
    m = _round(minutes) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _signed(value: float, unit: str = "") -> str:
    rounded = _round(value)
    text = f"{rounded:+d}" if rounded else "0"
    return f"{text} {unit}" if unit else text


def _signed_kg(value: float) -> str:
    """A difference in kilograms, with its sign; zero without one."""
    return f"{value:+.1f} kg" if round(value, 1) else "0.0 kg"


def _signed_km(meters: float) -> str:
    if not meters:
        return "0.00 km"
    return f"{meters / 1000:+.2f} km"


def _bedtime_diff(minutes: float) -> str:
    """A bedtime difference says earlier or later, not higher or lower."""
    rounded = _round(minutes)
    if not rounded:
        return "0 min"
    word = t("web.report.later" if rounded > 0 else "web.report.earlier")
    return f"{abs(rounded)} min {word}"


def _compare(item: dict, fmt, dfmt) -> str:
    """The value, then the previous one and the difference when there is one."""
    text = fmt(item["value"]) if item["value"] is not None else "-"
    if item["previous"] is not None:
        text += f" ({t('web.report.before', value=fmt(item['previous']))}"
        if item["difference"] is not None:
            text += f", {dfmt(item['difference'])}"
        elif item["value"] is not None:
            text += f", {t('web.report.few')}"
        text += ")"
    return text


REPORT_METRICS = (
    ("sleep", "web.sleep_average", _hm, lambda d: _signed(d, "min")),
    ("bedtime", "web.report.bedtime", _hhmm, _bedtime_diff),
    ("night_hr", "web.night_hr", lambda v: f"{_round(v)} bpm", lambda d: _signed(d, "bpm")),
    ("night_hrv", "web.hrv", lambda v: f"{_round(v)} ms", lambda d: _signed(d, "ms")),
    ("steps", "web.steps_average", lambda v: i18n.number(_round(v)), _signed),
    ("active", "web.active_average", lambda v: i18n.number(_round(v)), lambda d: _signed(d, "min")),
)


def _record_text(r: dict) -> tuple[str, object]:
    """The label and the formatter of one beaten record."""
    sport = f" ({r['sport']})" if "sport" in r else ""
    if r["kind"] == "steps":
        return t("web.most_steps"), lambda v: i18n.number(_round(v))
    if r["kind"] == "sleep":
        return t("web.longest_night"), _hm
    if r["kind"] == "distance":
        return t("web.longest_distance") + sport, lambda v: f"{v / 1000:.2f} km"
    if r["kind"] == "duration":
        return t("web.longest_duration") + sport, _duration
    if r["kind"] == "ascent":
        return t("web.highest_ascent") + sport, lambda v: f"{_round(v)} m"
    return t("web.fastest", distance=f"{r['meters'] / 1000:g} km") + sport, _duration


def _aligned(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Pad the labels so that the values line up in a column, as the other commands do."""
    width = max((len(label) for label, _ in rows), default=0)
    return [(label.ljust(width), text) for label, text in rows]


def cmd_report(args) -> None:
    root = copied_dir(args)
    start = data.parse_start(args.date) if args.date else date.today()
    found = report.report(
        root, data.days(root), data.sessions(root, i18n.language()), "month" if args.month else "week", start
    )
    kind = t("web.report.week" if found["period"] == "week" else "web.report.month")
    print(f"{kind} {t('web.report.range', first=found['start'], last=found['end'])}")
    if found["partial"] and found["previous_days"]:
        print(t("web.report.partial", n=found["previous_days"]))
    shown = False
    rows = []
    for name, label, fmt, dfmt in REPORT_METRICS:
        m = found["metrics"][name]
        if m["value"] is None:
            continue  # no data for this figure: no empty line
        shown = True
        days = t("web.report.days", n=m["count"], of=found["days"])
        rows.append((t(label).split(" (")[0], f"{_compare(m, fmt, dfmt)}, {days}"))
    for label, text in _aligned(rows):
        print(f"{label}  {text}")
    if found["training"]:
        shown = True
        print(t("web.report.training"))
        rows = []
        for sport, entry in found["training"].items():
            figures = (
                (t("web.sessions"), entry["count"], lambda v: i18n.number(_round(v)), _signed),
                (t("web.duration"), entry["duration"], _duration, lambda d: _signed(d / 60, "min")),
                (t("web.distance"), entry["distance"], lambda v: f"{v / 1000:.2f} km", _signed_km),
            )
            parts = [f"{label} {_compare(item, fmt, dfmt)}" for label, item, fmt, dfmt in figures]
            days = t("web.report.days", n=entry["days"], of=found["days"])
            rows.append((sport, ", ".join(parts) + f", {days}"))
        for label, text in _aligned(rows):
            print(f"  {label}  {text}")
    if found["records"]:
        shown = True
        print(t("web.report.records"))
        rows = []
        for r in found["records"]:
            label, fmt = _record_text(r)
            before = t("web.report.before", value=fmt(r["previous"]))
            rows.append((f"{r['date']}  {label}", f"{fmt(r['value'])} ({before})"))
        for label, text in _aligned(rows):
            print(f"  {label}  {text}")
    if not shown:
        print(t("web.report.no_data"))


def cmd_backup(args) -> None:
    encrypted = bool(args.recipient or args.recipients_file)
    target = args.file or Path(backup.default_name(datetime.now()) + (".age" if encrypted else ""))
    if not encrypted:
        print(t("cli.saved", n=backup.create(args.dir, target), file=target))
        return
    encryption.validate_recipients(args.recipient)
    if os.path.lexists(target):
        raise encryption.EncryptionError(t("error.exists", file=target))
    single = encryption.recipient_count(args.recipient, args.recipients_file) == 1
    with tempfile.TemporaryDirectory(prefix="nanuk-sync-") as directory:
        source = Path(directory) / "backup.zip"
        n = backup.create(args.dir, source)
        size = encryption.encrypt(source, target, args.recipient, args.recipients_file)
    print(t("cli.saved_encrypted", n=n, file=target, size=size))
    print(t("cli.encrypted_check"))
    if single:
        print(t("cli.one_recipient"), file=sys.stderr)


def _use_source(args, action):
    """Run action on a plain backup or a temporary decrypted copy."""
    encryption.validate_identities(args.identity)
    if not encryption.is_encrypted(args.file):
        return action(args.file)
    if not args.identity:
        raise encryption.EncryptionError(t("error.identity_required"))
    with encryption.decrypt(args.file, args.identity) as source:
        return action(source)


def cmd_verify(args) -> None:
    print(t("cli.verified", n=_use_source(args, backup.check)))


def cmd_import(args) -> None:
    result = _use_source(args, lambda source: backup.restore(source, args.dir))
    print(t("cli.imported", n=result.added, unchanged=result.unchanged, kept=result.kept))


def _hint(kind) -> str:
    allowed = kind.describe()
    if allowed["type"] == "choice":
        return ", ".join(allowed["choices"])
    if allowed["type"] == "number":
        return t("cli.range", low=allowed["min"], high=allowed["max"], unit=allowed["unit"])
    return "HH:MM"


def cmd_settings(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        for key, value in settings.read_all(watch).items():
            if value is not None:
                setting = settings.SETTINGS[key]
                name = f"{t(f'group.{setting.group}')} > {t(f'setting.{key}')}"
                print(f"{key:17} {value:12} {name} ({_hint(setting.kind)})")


def _ask(key: str = "cli.confirm") -> bool:
    return input(t(key)).strip().lower() in ("y", "yes", *t("cli.yes").split())


def _confirm(changes) -> bool:
    for c in changes:
        print(f"{c.key}: {c.old} -> {c.new}")
    return _ask()


def cmd_set(args) -> None:
    changes = {}
    for item in args.change:
        key, separator, value = item.partition("=")
        if not separator:
            raise settings.SettingError(t("error.expected_pair", item=item))
        changes[key.strip()] = value.strip()
    with open_watch(choose_port(args.device)) as watch:
        done = settings.change(watch, changes, (lambda changes: True) if args.yes else _confirm)
    print(t("cli.changed", n=len(done)))
    if done:
        print(t("cli.backup", directory=settings.backup_dir()))


def cmd_restore(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        print(t("cli.restored", file=settings.restore(watch, args.backup)))


def _route_line(route: routes.Route) -> str:
    points = t("cli.route_points", n=len(route.points))
    return f"{route.number:>4}  {route.name}  {route.length / 1000:.2f} km  {points}"


def cmd_routes(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        found = routes.list_routes(watch)
    if not found:
        print(t("cli.routes_empty"))
        return
    for route in found:
        print(_route_line(route))


def cmd_import_route(args) -> None:
    route = routes.read_gpx(args.file, args.name)
    points = routes.simplify(route.points)
    shown = t("cli.route_points", n=len(points))
    print(t("cli.route_preview", name=route.name, km=f"{route.length / 1000:.2f}", points=shown))
    print(t("cli.route_warning"), file=sys.stderr)
    if not args.yes and not _ask():
        return
    with open_watch(choose_port(args.device)) as watch:
        stored = routes.add_route(watch, route)
    print(t("cli.route_added", n=stored.number))


def cmd_export_route(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        route = routes.get_route(watch, args.number)
    try:
        with open(args.output, "xb") as f:  # never replace an existing file
            f.write(routes.to_gpx(route))
    except FileExistsError:
        raise routes.RouteError(t("error.exists", file=args.output)) from None
    print(args.output)


def cmd_remove_route(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        route = routes.get_route(watch, args.number)
        print(_route_line(route))
        if not _ask("cli.confirm_remove"):
            return
        routes.remove_route(watch, args.number)
    print(t("cli.route_removed", n=args.number))
    print(t("cli.backup", directory=settings.backup_dir()))


def cmd_clock(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        if args.set:
            watch.set_clock(datetime.now().astimezone())
        print(f"{watch.clock():%Y-%m-%d %H:%M:%S %z}")


def cmd_ls(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        for entry in watch.listdir(args.path):
            print(f"{'' if entry.is_dir else entry.size:>10}  {entry.name}")


def cmd_get(args) -> None:
    with open_watch(choose_port(args.device)) as watch:
        content = watch.read(args.path)
    target = args.output or Path(args.path.rsplit("/", 1)[1])
    try:
        with open(target, "xb") as f:  # never replace an existing file
            f.write(content)
    except FileExistsError:
        raise ValueError(t("error.exists", file=target)) from None
    print(target)


def cmd_web(args) -> None:
    from .web import serve

    serve(args.dir, args.http_port, not args.no_browser)


def cmd_app(args) -> None:
    from . import window
    from .web import serve

    if not window.available():
        print(t("cli.app_no_gtk"), file=sys.stderr)
        serve(args.dir, args.http_port, True)
        return
    raise SystemExit(window.run(args.dir, args.http_port))


class _Parser(argparse.ArgumentParser):
    """An argument parser with translated headings."""

    def __init__(self, **options):
        super().__init__(add_help=False, **options)
        self._positionals.title = t("cli.arguments")
        self._optionals.title = t("cli.options")
        self.add_argument("-h", "--help", action="help", help=t("cli.help.help"))


def parser() -> argparse.ArgumentParser:
    p = _Parser(prog="nanuk", description=t("cli.description"))
    p.add_argument("--version", action="version", version=f"Nanuk Sync {__version__}", help=t("cli.help.version"))
    p.add_argument("--lang", choices=i18n.languages(), help=t("cli.help.lang"))
    p.add_argument("--device", metavar=t("cli.serial"), help=t("cli.help.device"))
    directory = default_dir()
    p.add_argument("--dir", type=Path, default=directory, help=t("cli.help.dir", directory=directory))
    sub = p.add_subparsers(required=True, metavar=t("cli.command"), title=t("cli.commands"))

    def command(name: str, function):
        help = t(f"cli.help.{name}")
        c = sub.add_parser(name, help=help, description=help)
        c.set_defaults(function=function)
        return c

    command("info", cmd_info)
    c = command("sync", cmd_sync)
    c.add_argument("--all", action="store_true", help=t("cli.help.all"))
    c.add_argument("--no-clock", action="store_true", help=t("cli.help.no_clock"))
    c.add_argument("--bluetooth", action="store_true", help=t("cli.help.bluetooth"))
    c = command("auto", cmd_auto)
    group = c.add_mutually_exclusive_group()
    group.add_argument("--install", action="store_true", help=t("cli.help.auto_install"))
    group.add_argument("--uninstall", action="store_true", help=t("cli.help.auto_uninstall"))
    command("sessions", cmd_sessions)
    c = command("export", cmd_export)
    c.add_argument("session", nargs="*", help=t("cli.help.session"))
    c.add_argument("-f", "--format", choices=FORMATS, default="gpx", help=t("cli.help.format"))
    c.add_argument("-o", "--output", type=Path, default=Path("."), help=t("cli.help.output"))
    command("days", cmd_days)
    c = command("heart", cmd_heart)
    c.add_argument("day", nargs="?", metavar=t("cli.date"), help=t("cli.help.heart_day"))
    c.add_argument("--expected", action="store_true", help=t("cli.help.heart_expected"))
    c = command("weight", cmd_weight)
    group = c.add_mutually_exclusive_group()
    group.add_argument("--weigh", action="store_true", help=t("cli.help.weight_weigh"))
    group.add_argument("--remove", metavar=t("cli.weight.id"), help=t("cli.help.weight_remove"))
    # Written out: the text check must see the help key as a plain string.
    c = sub.add_parser("start-date", help=t("cli.help.start_date"), description=t("cli.help.start_date"))
    c.set_defaults(function=cmd_start_date)
    c.add_argument("day", nargs="?", metavar=t("cli.date"), help=t("cli.help.start_day"))
    c.add_argument("--clear", action="store_true", help=t("cli.help.start_clear"))
    command("advice", cmd_advice)
    c = command("ask", cmd_ask)
    c.add_argument("question", nargs="*", metavar=t("cli.ask.question"), help=t("cli.help.ask_question"))
    c.add_argument("--model", help=t("cli.help.ask_model"))
    c.add_argument("--metric", help=t("cli.help.ask_metric"))
    c.add_argument("--measure", help=t("cli.help.ask_measure"))
    c.add_argument("--period", help=t("cli.help.ask_period"))
    c.add_argument("--sport", help=t("cli.help.ask_sport"))
    group = c.add_mutually_exclusive_group()
    group.add_argument("--models", action="store_true", help=t("cli.help.ask_models"))
    group.add_argument("--prompt", action="store_true", help=t("cli.help.ask_prompt"))
    command("records", cmd_records)
    c = command("report", cmd_report)
    c.add_argument("--month", action="store_true", help=t("cli.help.report_month"))
    c.add_argument("date", nargs="?", metavar=t("cli.date"), help=t("cli.help.report_date"))
    c = command("backup", cmd_backup)
    c.add_argument("file", nargs="?", type=Path, help=t("cli.help.backup_file"))
    c.add_argument(
        "--recipient",
        action="append",
        default=[],
        metavar=t("cli.recipient"),
        help=t("cli.help.recipient"),
    )
    c.add_argument(
        "--recipients-file",
        type=Path,
        metavar=t("cli.recipients_file"),
        help=t("cli.help.recipients_file"),
    )
    c = command("verify", cmd_verify)
    c.add_argument("file", type=Path, help=t("cli.help.backup_source"))
    c.add_argument(
        "--identity",
        action="append",
        default=[],
        type=Path,
        metavar=t("cli.identity"),
        help=t("cli.help.identity"),
    )
    c = command("import", cmd_import)
    c.add_argument("file", type=Path, help=t("cli.help.backup_source"))
    c.add_argument(
        "--identity",
        action="append",
        default=[],
        type=Path,
        metavar=t("cli.identity"),
        help=t("cli.help.identity"),
    )
    command("settings", cmd_settings)
    c = command("set", cmd_set)
    c.add_argument("change", nargs="+", metavar=t("cli.pair"))
    c.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    c = command("restore", cmd_restore)
    c.add_argument("backup", type=Path, help=t("cli.help.settings_backup"))
    command("routes", cmd_routes)
    c = sub.add_parser("import-route", help=t("cli.help.import_route"), description=t("cli.help.import_route"))
    c.set_defaults(function=cmd_import_route)
    c.add_argument("file", type=Path, help=t("cli.help.gpx_file"))
    c.add_argument("--name", help=t("cli.help.name"))
    c.add_argument("-y", "--yes", action="store_true", help=t("cli.help.yes"))
    c = sub.add_parser("export-route", help=t("cli.help.export_route"), description=t("cli.help.export_route"))
    c.set_defaults(function=cmd_export_route)
    c.add_argument("number", type=int, metavar=t("cli.route_number"), help=t("cli.help.route_number"))
    c.add_argument("-o", "--output", type=Path, required=True, help=t("cli.help.gpx_output"))
    c = sub.add_parser("remove-route", help=t("cli.help.remove_route"), description=t("cli.help.remove_route"))
    c.set_defaults(function=cmd_remove_route)
    c.add_argument("number", type=int, metavar=t("cli.route_number"), help=t("cli.help.route_number"))
    c = command("clock", cmd_clock)
    c.add_argument("--set", action="store_true", help=t("cli.help.set_clock"))
    c = command("ls", cmd_ls)
    c.add_argument("path", nargs="?", default="/", help=t("cli.help.path"))
    c = command("get", cmd_get)
    c.add_argument("path", help=t("cli.help.path"))
    c.add_argument("output", nargs="?", type=Path, help=t("cli.help.target"))
    c = command("web", cmd_web)
    c.add_argument("--http-port", type=int, default=8017, help=t("cli.help.http_port"))
    c.add_argument("--no-browser", action="store_true", help=t("cli.help.no_browser"))
    c = command("app", cmd_app)
    c.add_argument("--http-port", type=int, default=8017, help=t("cli.help.http_port"))
    return p


def _choose_language(argv: list[str] | None) -> None:
    """Look for --lang first, since the parser itself is translated."""
    early = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    early.add_argument("--lang")
    wanted = early.parse_known_args(argv)[0].lang
    i18n.use(i18n.match([wanted]) if wanted else i18n.system_language())


def explain(error: Exception) -> str:
    return t("error.protocol", detail=error) if isinstance(error, wire.WireError) else str(error)


def main(argv: list[str] | None = None) -> int:
    _choose_language(argv)
    args = parser().parse_args(argv)
    try:
        args.function(args)
    except (DeviceError, ValueError, OSError) as e:
        print(f"nanuk: {explain(e)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
