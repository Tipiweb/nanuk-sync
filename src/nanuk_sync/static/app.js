// -- language --------------------------------------------------------------

const about = await (await fetch("/api/app")).json();
const lang = [localStorage.getItem("language"), ...navigator.languages].map(l => l?.split("-")[0]).find(l => l in about.languages) ?? "en";
const texts = await (await fetch(`/api/texts?lang=${lang}`)).json();
const plural = new Intl.PluralRules(lang);
document.documentElement.lang = lang;

// Same rules as t() in i18n.py: the value named n chooses the plural form.
function t(key, values = {}) {
  let text = texts[key];
  if (typeof text === "object") text = text[plural.select(values.n)] ?? text.other;
  return text.replace(/\{(\w+)\}/g, (_, name) => values[name]);
}

const DAYS_SHOWN = 28;

const $ = id => document.getElementById(id);
const number = (v, digits = 0) => v == null ? "–" : v.toLocaleString(lang, { maximumFractionDigits: digits, minimumFractionDigits: digits });
const pad = n => String(n).padStart(2, "0");
const clock = s => { s = Math.round(s); const h = Math.floor(s / 3600); return (h ? h + ":" + pad(Math.floor(s / 60) % 60) : Math.floor(s / 60)) + ":" + pad(s % 60); };
const hours = m => m == null ? "–" : `${Math.floor(m / 60)} h ${pad(m % 60)}`;
// Times are shown as recorded by the watch, not converted to the browser's zone.
const wall = iso => new Date(iso.slice(0, 19) + "Z");
const day = iso => new Date(iso.slice(0, 10) + "T00:00Z").toLocaleDateString(lang, { day: "numeric", month: "short", timeZone: "UTC" });
const fullDay = iso => new Date(iso.slice(0, 10) + "T00:00Z").toLocaleDateString(lang, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const time = iso => wall(iso).toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
function gap(s) {
  s = Math.abs(s);
  if (s >= 172800) return t("web.gap_days", { n: Math.round(s / 86400) });
  return s >= 7200 ? `${Math.round(s / 3600)} h` : s >= 120 ? `${Math.round(s / 60)} min` : `${s} s`;
}

function add(parent, tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e ? e[k] = v : e.setAttribute(k, v);
  e.append(...children);
  parent?.append(e);
  return e;
}
function svg(parent, tag, attributes = {}, text) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attributes)) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  parent?.append(e);
  return e;
}
async function api(path, body) {
  const r = await fetch(path, body === undefined ? { headers: { "Accept-Language": lang } } : {
    method: "POST", headers: { "Accept-Language": lang, "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const result = await r.json();
  if (!r.ok) throw new Error(result.error);
  return result;
}
function say(text, bad = false) {
  const m = $("message");
  m.hidden = !text;
  m.textContent = text ?? "";
  m.classList.toggle("bad", bad);
}

// -- tooltip ---------------------------------------------------------------

function tip(x, y, title, rows) {
  const t = $("tooltip");
  t.replaceChildren();
  add(t, "div", { className: "muted", textContent: title });
  for (const [value, label] of rows) add(t, "div", {}, add(null, "strong", { textContent: value }), label);
  t.hidden = false;
  const box = t.getBoundingClientRect();
  t.style.left = Math.min(x + 14, innerWidth - box.width - 8) + "px";
  t.style.top = Math.max(8, y - box.height - 10) + "px";
}
const hideTip = () => { $("tooltip").hidden = true; };

// -- charts ----------------------------------------------------------------

// Draw at the width shown on screen, so that text keeps its size.
const innerWidthOf = card => Math.max(260, card.clientWidth - 32);
function ticks(low, high, count = 4) {
  const raw = (high - low || 1) / count, power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * power).find(s => s >= raw);
  const out = [];
  for (let v = Math.floor(low / step) * step; v < high + step * .999; v += step) out.push(+v.toFixed(6));
  return out;
}
function frame(parent, label, W, height, marks, y, left) {
  const root = svg(parent, "svg", { viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": label });
  marks.forEach((v, i) => {
    svg(root, "line", { x1: left, x2: W, y1: y(v), y2: y(v), class: i ? "gridline" : "baseline" });
    svg(root, "text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, number(v, v % 1 ? 1 : 0));
  });
  return root;
}

function lineChart(parent, title, xs, ys, digits, cursor) {
  const known = ys.filter(v => v != null);
  if (!known.length) return;
  const card = add(parent, "section", { className: "card" });
  add(card, "h3", { textContent: title });
  const W = innerWidthOf(card), H = 170, left = 40, marks = ticks(known.reduce((a, b) => Math.min(a, b)), known.reduce((a, b) => Math.max(a, b)));
  const low = marks[0], high = marks.at(-1), end = xs.at(-1) || 1;
  const x = v => left + v / end * (W - left - 6), y = v => H - 24 - (v - low) / (high - low) * (H - 34);
  const root = frame(card, title, W, H, marks, y, left);
  const step = [60, 120, 300, 600, 900, 1800, 3600].find(s => end / s <= W / 90) ?? 7200;
  for (let s = 0; s <= end; s += step) svg(root, "text", { x: x(s), y: H - 6, "text-anchor": s ? "middle" : "start" }, clock(s));
  let d = "", pen = false;
  ys.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? "L" : "M"}${x(xs[i]).toFixed(1)} ${y(v).toFixed(1)}`; pen = true; });
  svg(root, "path", { d, class: "line" });
  const cross = svg(root, "line", { y1: 8, y2: H - 24, class: "cross", visibility: "hidden" });
  const dot = svg(root, "circle", { r: 5, class: "dot", visibility: "hidden" });
  cursor.follow(i => {
    const shown = i != null && ys[i] != null ? "visible" : "hidden";
    cross.setAttribute("visibility", i != null ? "visible" : "hidden");
    dot.setAttribute("visibility", shown);
    if (i == null) return;
    cross.setAttribute("x1", x(xs[i])); cross.setAttribute("x2", x(xs[i]));
    if (ys[i] != null) { dot.setAttribute("cx", x(xs[i])); dot.setAttribute("cy", y(ys[i])); }
  });
  cursor.rows.push(i => [number(ys[i], digits), title]);
  root.addEventListener("pointermove", e => {
    const box = root.getBoundingClientRect();
    const share = ((e.clientX - box.left) / box.width * W - left) / (W - left - 6);
    cursor.move(Math.round(Math.min(1, Math.max(0, share)) * (xs.length - 1)), e);
  });
  root.addEventListener("pointerleave", () => cursor.move(null));
}

function trackMap(parent, lat, lon, cursor) {
  const known = lat.map((v, i) => v == null ? null : i).filter(i => i != null);
  if (known.length < 2) return false;
  const card = add(parent, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.track") });
  const scale = Math.cos(lat[known[0]] * Math.PI / 180);
  const px = known.map(i => lon[i] * scale), py = known.map(i => -lat[i]);
  const min = a => a.reduce((x, y) => Math.min(x, y)), max = a => a.reduce((x, y) => Math.max(x, y));
  const x0 = min(px), y0 = min(py), w = max(px) - x0, h = max(py) - y0, S = 400, k = (S - 24) / (Math.max(w, h) || 1);
  const at = i => [12 + (lon[i] * scale - x0) * k + (S - 24 - w * k) / 2, 12 + (-lat[i] - y0) * k];
  const root = svg(card, "svg", { viewBox: `0 0 ${S} ${h * k + 24}`, role: "img", "aria-label": t("web.track") });
  svg(root, "path", { d: known.map((i, n) => (n ? "L" : "M") + at(i).map(v => v.toFixed(1)).join(" ")).join(""), class: "line" });
  const [sx, sy] = at(known[0]);
  svg(root, "circle", { cx: sx, cy: sy, r: 5, class: "end" });
  const dot = svg(root, "circle", { r: 6, class: "dot", visibility: "hidden" });
  cursor.follow(i => {
    const shown = i != null && lat[i] != null;
    dot.setAttribute("visibility", shown ? "visible" : "hidden");
    if (shown) { const [cx, cy] = at(i); dot.setAttribute("cx", cx); dot.setAttribute("cy", cy); }
  });
  return true;
}

function bars(parent, title, items, series, digits) {
  const card = add(parent, "section", { className: "card" });
  add(card, "h3", { textContent: title });
  if (series.length > 1) {
    const legend = add(card, "div", { className: "legend" });
    series.forEach(s => {
      const item = add(legend, "span");
      svg(svg(item, "svg", { viewBox: "0 0 10 10", "aria-hidden": "true" }), "rect", { width: 10, height: 10, rx: 2, class: s.fill });
      item.append(s.name);
    });
  }
  const total = d => series.reduce((sum, s) => sum + (s.value(d) ?? 0), 0);
  const W = innerWidthOf(card), H = 220, left = 48, marks = ticks(0, Math.max(1, ...items.map(total))), y = v => H - 24 - v / marks.at(-1) * (H - 34);
  const root = frame(card, title, W, H, marks, y, left);
  const slot = (W - left) / items.length, width = Math.min(24, slot - 4);
  items.forEach((d, i) => {
    const x = left + slot * i + (slot - width) / 2;
    const present = series.filter(s => s.value(d) > 0);
    const hit = svg(root, "rect", { x: left + slot * i, y: 8, width: slot, height: H - 32, class: "hit", tabindex: 0 });
    let base = 0;
    present.forEach((s, n) => {
      const top = y(base + s.value(d)), bottom = y(base) - (n ? 2 : 0), r = n === present.length - 1 ? Math.min(4, width / 2, bottom - top) : 0;
      if (bottom > top) svg(root, "path", {
        class: s.fill, "pointer-events": "none",
        d: `M${x} ${bottom}V${top + r}q0 ${-r} ${r} ${-r}h${width - 2 * r}q${r} 0 ${r} ${r}V${bottom}z`,
      });
      base += s.value(d);
    });
    if (i % Math.ceil(items.length / (W / 90)) === 0) svg(root, "text", { x: x + width / 2, y: H - 6, "text-anchor": "middle" }, day(d.date));
    const rows = series.map(s => [s.show(d), series.length > 1 ? s.name : title]);
    const show = (cx, cy) => tip(cx, cy, fullDay(d.date), rows);
    hit.setAttribute("aria-label", `${fullDay(d.date)}: ` + rows.map(r => r.join(" ")).join(", "));
    hit.addEventListener("pointermove", e => show(e.clientX, e.clientY));
    hit.addEventListener("focus", () => { const b = hit.getBoundingClientRect(); show(b.left, b.top + 40); });
    hit.addEventListener("pointerleave", hideTip);
    hit.addEventListener("blur", hideTip);
  });
}

function table(parent, columns, items) {
  const t = add(add(parent, "div", { className: "scroll" }), "table");
  const head = add(add(t, "thead"), "tr");
  columns.forEach(c => add(head, "th", { textContent: c.name, className: c.text ? "" : "num", scope: "col" }));
  const body = add(t, "tbody");
  for (const item of items) {
    const row = add(body, "tr");
    for (const c of columns) add(row, "td", { className: c.text ? "" : "num" }, c.show(item));
  }
}

// -- views -----------------------------------------------------------------

const EMPTY = { sessions: [], days: [] };
let devices = [], serial = null, history = EMPTY, current = "sessions", request = 0;

function showSessions(view) {
  if (!history.sessions.length) return add(view, "p", { className: "muted", textContent: t("web.empty") });
  table(add(view, "section", { className: "card" }), [
    { name: t("web.sport"), text: true, show: s => add(null, "button", { textContent: s.title, onclick: () => open(() => showSession(view, s)) }) },
    { name: t("web.date"), text: true, show: s => `${fullDay(s.start)}, ${time(s.start)}` },
    { name: t("web.duration"), show: s => clock(s.duration) },
    { name: t("web.distance"), show: s => `${number(s.distance / 1000, 2)} km` },
    { name: t("web.avg_hr"), show: s => number(s.hr_avg) },
    { name: t("web.calories"), show: s => number(s.calories) },
  ], history.sessions);
}

async function showSession(view, s) {
  const mine = request;
  const detail = await api(`${base()}/session/${s.id}`);
  if (mine !== request) return;
  const top = add(view, "div", { className: "row" });
  add(top, "button", { textContent: t("web.back"), onclick: () => select("sessions") });
  for (const f of ["gpx", "tcx"]) add(top, "a", { className: "button", href: `/export/${encodeURIComponent(serial)}/${s.id}.${f}?lang=${lang}`, textContent: f.toUpperCase(), download: "" });
  add(view, "h2", { textContent: `${s.title}, ${fullDay(s.start)}` }).style.marginTop = "16px";
  const tiles = add(view, "dl", { className: "tiles" });
  const tile = (name, value) => { const d = add(tiles, "div"); add(d, "dt", { textContent: name }); add(d, "dd", { textContent: value }); };
  const climbed = key => detail.exercises.some(e => e[key] != null) ? `${number(detail.exercises.reduce((n, e) => n + (e[key] ?? 0), 0))} m` : "–";
  tile(t("web.duration"), clock(s.duration));
  tile(t("web.distance"), `${number(s.distance / 1000, 2)} km`);
  tile(t("web.avg_hr"), number(s.hr_avg));
  tile(t("web.max_hr"), number(s.hr_max));
  tile(t("web.ascent"), climbed("ascent"));
  tile(t("web.descent"), climbed("descent"));
  tile(t("web.calories"), number(s.calories));
  for (const e of detail.exercises) {
    if (detail.exercises.length > 1) add(view, "h2", { textContent: e.sport });
    const p = e.points, followers = [], cursor = { rows: [], follow: f => followers.push(f) };
    cursor.move = (i, event) => {
      followers.forEach(f => f(i));
      i == null ? hideTip() : tip(event.clientX, event.clientY, clock(p.elapsed[i]), cursor.rows.map(r => r(i)));
    };
    const split = add(view, "div", { className: "split" }), left = add(split, "div"), right = add(split, "div");
    if (!trackMap(left, p.lat, p.lon, cursor)) { left.remove(); split.className = ""; }
    lineChart(right, t("web.heart_rate"), p.elapsed, p.hr, 0, cursor);
    lineChart(right, t("web.altitude"), p.elapsed, p.altitude, 0, cursor);
    lineChart(right, t("web.speed"), p.elapsed, p.speed, 1, cursor);
  }
}

function showDays(view) {
  if (!history.days.length) return add(view, "p", { className: "muted", textContent: t("web.empty") });
  const walked = history.days.filter(d => d.steps != null).slice(-DAYS_SHOWN), slept = history.days.filter(d => d.sleep_minutes != null).slice(-DAYS_SHOWN);
  if (walked.length) bars(view, `${t("web.steps")} · ${t("web.recorded", { n: walked.length })}`, walked, [{ name: t("web.steps"), fill: "f1", value: d => d.steps, show: d => number(d.steps) }]);
  const stage = (name, key, fill) => ({ name, fill, value: d => d[key] / 60, show: d => hours(d[key]) });
  if (slept.length) bars(view, `${t("web.sleep")} · ${t("web.recorded", { n: slept.length })}`, slept, [stage(t("web.deep"), "deep_minutes", "f1"), stage(t("web.light"), "light_minutes", "f2"), stage(t("web.rem"), "rem_minutes", "f3")]);
  const details = add(view, "details", { className: "card" });
  add(details, "summary", { textContent: t("web.table") });
  table(details, [
    { name: t("web.date"), text: true, show: d => fullDay(d.date) },
    { name: t("web.steps"), show: d => number(d.steps) },
    { name: t("web.calories"), show: d => number(d.calories) },
    { name: t("web.night"), show: d => d.sleep_start ? `${d.sleep_start} – ${d.sleep_end}` : "–" },
    { name: t("web.asleep"), show: d => hours(d.sleep_minutes) },
    { name: t("web.deep"), show: d => hours(d.deep_minutes) },
    { name: t("web.light"), show: d => hours(d.light_minutes) },
    { name: t("web.rem"), show: d => hours(d.rem_minutes) },
    { name: t("web.night_hr"), show: d => number(d.night_hr) },
    { name: t("web.hrv"), show: d => number(d.night_hrv) },
  ], history.days.toReversed());
}

async function showSettings(view) {
  const mine = request;
  if (!device()?.connected) return add(view, "p", { className: "muted", textContent: t("web.offline") });
  const found = await api(`${base()}/settings`);
  if (mine !== request) return;
  if (!found.settings.length) return add(view, "p", { className: "muted", textContent: t("web.no_settings") });
  if (found.read_only) add(view, "p", { className: "muted", textContent: t("web.read_only") }).style.marginBottom = "16px";
  const changes = {}, saveText = n => n ? t("web.save_changes", { n }) : t("web.save");
  const bar = add(null, "div", { className: "row" });
  const save = add(bar, "button", { className: "primary", textContent: t("web.save"), disabled: true });
  add(bar, "p", { className: "muted", textContent: t("web.backup") });
  for (const [group, present] of Map.groupBy(found.settings, s => s.group)) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: t(`group.${group}`) });
    const fields = add(card, "div", { className: "fields" });
    for (const s of present) {
      const key = s.key, label = add(fields, "label", {}, add(null, "span", { textContent: t(`setting.${key}`) }));
      const holder = add(label, "span");
      let input;
      if (s.type === "choice") {
        input = add(holder, "select");
        // A value this app does not know stays selected and is never sent back.
        const known = s.choices.includes(s.value) ? s.choices : [s.value, ...s.choices];
        known.forEach(c => add(input, "option", { value: c, textContent: texts[`value.${c}`] ?? c }));
      } else if (s.type === "time") input = add(holder, "input", { type: "time", required: true });
      else {
        input = add(holder, "input", { type: "number", min: s.min, max: s.max, step: s.step, required: true });
        add(holder, "span", { className: "unit", textContent: ` ${s.unit}` });
      }
      input.value = s.value;
      input.disabled = found.read_only;
      input.addEventListener("input", () => {
        input.value === s.value ? delete changes[key] : changes[key] = input.value;
        label.classList.toggle("changed", key in changes);
        const count = Object.keys(changes).length;
        save.textContent = saveText(count);
        save.disabled = !count || !!view.querySelector(":invalid");
      });
    }
  }
  if (!found.read_only) view.append(bar);
  save.onclick = async () => {
    save.disabled = true;
    save.textContent = t("web.saving");
    try {
      const { changed } = await api(`${base()}/settings`, changes);
      await select("settings");
      say(t("web.saved", { n: changed.length }));
    } catch (e) {
      say(e.message, true);
      save.disabled = false;
      save.textContent = saveText(Object.keys(changes).length);
    }
  };
}

async function open(show) {
  request++;
  hideTip();
  say();
  $("view").replaceChildren();
  try { await show(); } catch (e) { say(e.message, true); }
}
function select(tab) {
  current = tab;
  for (const b of $("tabs").children) b.setAttribute("aria-selected", b.dataset.tab === tab);
  return open(() => ({ sessions: showSessions, days: showDays, settings: showSettings })[tab]($("view")));
}

const device = () => devices.find(d => d.serial === serial);
const base = () => `/api/${encodeURIComponent(serial)}`;

async function refresh() {
  try {
    devices = await api("/api/devices");
  } catch (e) {
    $("watch").textContent = e.message;
    return;
  }
  if (!device()) serial = (devices.find(d => d.connected) ?? devices[0])?.serial ?? null;
  const list = $("device");
  list.hidden = devices.length < 2;
  list.replaceChildren(...devices.map(d => add(null, "option", { value: d.serial, textContent: `${d.name} (${d.serial})` })));
  list.value = serial;
  const d = device();
  const parts = !d?.connected ? [t("web.offline")] : d.error ? [d.error] : [
    devices.length < 2 && d.name, d.read_only && t("web.old_model"), d.battery != null && t("web.battery", { percent: d.battery }),
    d.clock && t("web.clock", { time: `${fullDay(d.clock)}, ${time(d.clock)}` }),
  ];
  $("watch").textContent = parts.filter(Boolean).join(" · ");
  $("sync").disabled = !d?.connected || busy;
}
async function reload() {
  history = serial ? await api(`${base()}/history`) : EMPTY;
  await select(current);
}

let busy = false;
$("sync").textContent = t("web.sync");
$("sync").onclick = async () => {
  busy = $("sync").disabled = $("device").disabled = true;
  $("sync").textContent = t("web.syncing");
  try {
    const { copied, drift } = await api(`${base()}/sync`, {});
    await reload();
    const fixed = Math.abs(drift) > 2 ? t("web.clock_fixed", { gap: gap(drift) }) : t("web.clock_right");
    say(t("web.synced", { n: copied }) + (drift == null ? "" : " " + fixed));
  } catch (e) { say(e.message, true); }
  busy = $("device").disabled = false;
  $("sync").textContent = t("web.sync");
  refresh();
};
$("device").setAttribute("aria-label", t("web.device"));
$("device").onchange = async () => {
  serial = $("device").value;
  try { await reload(); } catch (e) { say(e.message, true); }
  refresh();
};
for (const tab of ["sessions", "days", "settings"]) {
  const b = add($("tabs"), "button", { textContent: t(`web.${tab}`), onclick: () => select(tab) });
  b.dataset.tab = tab;
  b.setAttribute("role", "tab");
}
const languageList = $("language");
languageList.setAttribute("aria-label", t("web.language"));
languageList.append(...Object.entries(about.languages).map(([value, textContent]) => add(null, "option", { value, textContent, lang: value })));
languageList.value = lang;
languageList.onchange = () => { localStorage.setItem("language", languageList.value); location.reload(); };
$("version").textContent = `Nanuk Sync ${about.version}`;
$("view").textContent = t("web.loading");
await refresh();
try { await reload(); } catch (e) { say(e.message, true); }
setInterval(async () => {
  if (document.hidden || busy) return;
  const before = serial;
  await refresh();
  if (serial !== before && !busy) reload().catch(e => say(e.message, true));
}, 15000);
