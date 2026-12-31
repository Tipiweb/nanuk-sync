import { arrange } from "./arrange.js";
import { aurora } from "./aurora.js";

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

const $ = id => document.getElementById(id);
const movingSky = () => localStorage.getItem("background") !== "off";
const sky = aurora($("sky"));
sky.animate(movingSky());
const number = (v, digits = 0) => v == null ? "–" : v.toLocaleString(lang, { maximumFractionDigits: digits, minimumFractionDigits: digits });
const bare = name => name.replace(/ \(.*/, ""); // without its unit
const signed1 = v => v > 0 ? `+${number(v, 1)}` : number(v, 1);
const pad = n => String(n).padStart(2, "0");
const clock = s => { s = Math.round(s); const h = Math.floor(s / 3600); return (h ? h + ":" + pad(Math.floor(s / 60) % 60) : Math.floor(s / 60)) + ":" + pad(s % 60); };
const hours = m => m == null ? "–" : `${Math.floor(m / 60)} h ${pad(m % 60)}`;
// Times are shown as recorded by the watch, not converted to the browser's zone.
const wall = iso => new Date(iso.slice(0, 19) + "Z");
const day = iso => new Date(iso.slice(0, 10) + "T00:00Z").toLocaleDateString(lang, { day: "numeric", month: "short", timeZone: "UTC" });
const fullDay = iso => new Date(iso.slice(0, 10) + "T00:00Z").toLocaleDateString(lang, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const longDay = iso => new Date(iso + "T00:00Z").toLocaleDateString(lang, { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const hhmm = m => { const r = ((Math.round(m) % 1440) + 1440) % 1440; return `${pad(Math.floor(r / 60))}:${pad(r % 60)}`; };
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
let sayTimer = 0;
function say(text, bad = false) {
  const m = $("message");
  m.hidden = !text;
  m.textContent = text ?? "";
  m.classList.toggle("bad", bad);
  clearTimeout(sayTimer);
  if (text && !bad) sayTimer = setTimeout(() => say(), 9000); // an error stays until the next action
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
function frame(parent, label, W, height, marks, y, left, format = v => number(v, v % 1 ? 1 : 0)) {
  const root = svg(parent, "svg", { viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": label });
  marks.forEach((v, i) => {
    svg(root, "line", { x1: left, x2: W, y1: y(v), y2: y(v), class: i ? "gridline" : "baseline" });
    svg(root, "text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, format(v));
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

// The period shown is made of days, weeks or months: always about as many marks.
const RANGES = { days: 28, weeks: 26, months: 24 };
let range = "days";
const utc = date => new Date(date + "T00:00Z");
const iso = (d, from = 0, to = 10) => d.toISOString().slice(from, to);
function begin(d) {
  if (range === "weeks") d.setUTCDate(d.getUTCDate() - (d.getUTCDay() + 6) % 7);
  if (range === "months") d.setUTCDate(1);
  return d;
}
/** Group items by day, week or month, up to the last one. Slots without data stay, so that gaps show. */
function slots(items) {
  const found = new Map(), at = begin(utc(items.at(-1).date));
  for (let n = 0; n < RANGES[range]; n++) {
    found.set(iso(at), []);
    at.setUTCDate(at.getUTCDate() - 1);
    begin(at);
  }
  for (const item of items) found.get(iso(begin(utc(item.date))))?.push(item);
  return [...found].reverse().map(([date, inside]) => ({ date, items: inside }));
}
const mean = values => values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
const meanOf = (slot, value) => mean(slot.items.map(value).filter(v => v != null));
const slotLabel = s => range === "months" ? utc(s.date).toLocaleDateString(lang, { month: "short", timeZone: "UTC" }) : day(s.date);
function slotTitle(s) {
  if (range === "days") return fullDay(s.date);
  const name = range === "weeks" ? t("web.week_of", { date: fullDay(s.date) })
    : utc(s.date).toLocaleDateString(lang, { month: "long", year: "numeric", timeZone: "UTC" });
  return name;
}
const perDay = title => range === "days" ? title : `${title} · ${t("web.daily_mean")}`;

function rangePicker(view, redraw) {
  const row = add(view, "div", { className: "row filter" });
  const list = add(add(row, "label", {}, t("web.period") + " "), "select");
  Object.keys(RANGES).forEach(value => add(list, "option", { value, textContent: t(`web.range.${value}`) }));
  list.value = range;
  const box = add(view, "div");
  const draw = () => { hideTip(); box.replaceChildren(); redraw(box); };
  list.onchange = () => { range = list.value; draw(); };
  draw();
}

function legend(card, entries) {
  const box = add(card, "div", { className: "legend" });
  for (const { name, fill, shape = "rect" } of entries) {
    const item = add(box, "span"), icon = svg(item, "svg", { viewBox: "0 0 10 10", "aria-hidden": "true" });
    if (shape === "rect") svg(icon, "rect", { width: 10, height: 10, rx: 2, class: fill });
    if (shape === "dot") svg(icon, "circle", { cx: 5, cy: 5, r: 4, class: fill });
    if (shape === "mark") svg(icon, "rect", { y: 2.5, width: 10, height: 5, rx: 1.5, class: fill });
    if (shape === "line") svg(icon, "path", { d: "M0 5H10", class: fill });
    item.append(name);
  }
}

/** The frame, dates and tooltips shared by every chart over time. */
function slotChart(parent, title, list, { marks, y, H = 220, format, entries, rows, draw, pick }) {
  const card = add(parent, "section", { className: "card" });
  add(card, "h3", { textContent: title });
  if (entries) legend(card, entries);
  const W = innerWidthOf(card), left = 48, root = frame(card, title, W, H, marks, y, left, format);
  const slot = (W - left) / list.length, every = Math.ceil(list.length / (W / 90));
  list.forEach((s, i) => {
    const x = left + slot * i;
    if (s.items.length) {
      const hit = svg(root, "rect", { x, y: 8, width: slot, height: H - 32, class: "hit", tabindex: 0 });
      const count = range === "days" ? [] : [[t("web.mean_of", { n: s.items.length }), ""]];
      const lines = () => [...rows(s), ...(s.sum ? [] : count)];
      const show = (cx, cy) => tip(cx, cy, slotTitle(s), lines());
      hit.setAttribute("aria-label", `${slotTitle(s)}: ` + lines().map(r => r.join(" ").trim()).join(", "));
      hit.addEventListener("pointermove", e => show(e.clientX, e.clientY));
      hit.addEventListener("focus", () => { const b = hit.getBoundingClientRect(); show(b.left, b.top + 40); });
      hit.addEventListener("pointerleave", hideTip);
      hit.addEventListener("blur", hideTip);
      if (pick && range === "days") {
        hit.classList.add("pick");
        hit.addEventListener("click", () => pick(s.date));
        hit.addEventListener("keydown", e => { if (e.key === "Enter") pick(s.date); });
      }
    }
    if ((list.length - 1 - i) % every === 0) svg(root, "text", { x: x + slot / 2, y: H - 6, "text-anchor": "middle" }, slotLabel(s));
  });
  draw(root, (i, width) => left + slot * i + (slot - width) / 2, slot);
}

/** One bar, or stacked bars, for each day, week or month. A series has a name, a fill, a value(slot) and a show(slot).
 *  With overlay, the first series is drawn as a short mark over the bars of the second:
 *  a comparison of two periods, not a stack that adds them up. */
function bars(parent, title, list, series, H = 220, overlay = false) {
  const over = overlay && series.length > 1;
  const total = over
    ? s => Math.max(...series.map(x => x.value(s) ?? 0))
    : s => series.reduce((sum, x) => sum + (x.value(s) ?? 0), 0);
  const marks = ticks(0, Math.max(1, ...list.map(total))), y = v => H - 24 - v / marks.at(-1) * (H - 34);
  slotChart(parent, title, list, {
    marks, y, H, entries: series.length > 1 ? series : null,
    rows: s => series.map(x => [x.show(s), series.length > 1 ? x.name : title]),
    draw(root, at, slot) {
      const width = Math.min(24, slot - 4);
      list.forEach((s, i) => {
        const x = at(i, width);
        if (over) {
          const bar = series[1], mark = series[0], v = bar.value(s), m = mark.value(s);
          if (v > 0) {
            const top = y(v), bottom = y(0), r = Math.max(0, Math.min(4, width / 2, bottom - top));
            if (bottom > top) svg(root, "path", {
              class: bar.fill, "pointer-events": "none",
              d: `M${x} ${bottom}V${top + r}q0 ${-r} ${r} ${-r}h${width - 2 * r}q${r} 0 ${r} ${r}V${bottom}z`,
            });
          }
          if (m > 0) svg(root, "rect", { x: x - 2, y: y(m) - 2.5, width: width + 4, height: 5, rx: 1.5, class: mark.fill, "pointer-events": "none" });
          return;
        }
        const present = series.filter(c => c.value(s) > 0);
        let base = 0;
        present.forEach((c, n) => {
          const top = y(base + c.value(s)), bottom = y(base) - (n ? 2 : 0), r = n === present.length - 1 ? Math.max(0, Math.min(4, width / 2, bottom - top)) : 0;
          if (bottom > top) svg(root, "path", {
            class: c.fill, "pointer-events": "none",
            d: `M${x} ${bottom}V${top + r}q0 ${-r} ${r} ${-r}h${width - 2 * r}q${r} 0 ${r} ${r}V${bottom}z`,
          });
          base += c.value(s);
        });
      });
    },
  });
}

/** Values that vary around a level: a dot for each, and a line for the average of the last 7 days. */
function trend(parent, title, items, key, unit, each = t("web.each_night"), digits = 0) {
  const known = items.filter(d => d[key] != null);
  if (!known.length) return;
  const list = slots(known), H = 180;
  const values = list.map(s => meanOf(s, d => d[key]));
  // A week needs three values for its average to mean something.
  const smooth = range !== "days" ? values : list.map(s => {
    const to = utc(s.date), week = known.filter(d => { const ago = (to - utc(d.date)) / 864e5; return ago >= 0 && ago < 7; });
    return week.length >= 3 ? mean(week.map(d => d[key])) : null;
  });
  const all = [...values, ...smooth].filter(v => v != null), marks = ticks(Math.min(...all), Math.max(...all), 3);
  const y = v => H - 24 - (v - marks[0]) / (marks.at(-1) - marks[0] || 1) * (H - 34);
  slotChart(parent, perDay(title), list, {
    marks, y, H,
    entries: range === "days" ? [{ name: each, fill: "point", shape: "dot" }, { name: t("web.week_mean"), fill: "line", shape: "line" }] : null,
    rows: s => {
      const i = list.indexOf(s), rows = [[`${number(values[i], digits)} ${unit}`, range === "days" ? each : ""]];
      if (range === "days" && smooth[i] != null) rows.push([`${number(smooth[i], digits)} ${unit}`, t("web.week_mean")]);
      return rows;
    },
    draw(root, at) {
      let d = "", pen = false;
      smooth.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? "L" : "M"}${at(i, 0)} ${y(v)}`; pen = true; });
      svg(root, "path", { d, class: "line", "pointer-events": "none" });
      values.forEach((v, i) => { if (v != null) svg(root, "circle", { cx: at(i, 0), cy: y(v), r: 4, class: "point", "pointer-events": "none" }); });
    },
  });
}

/** When each night begins and ends, the evening at the top. */
function schedule(parent, nights, pick) {
  const H = 240, list = slots(nights);
  const bed = d => { const [h, m] = d.sleep_start.split(":").map(Number); return (h * 60 + m + 720) % 1440 - 720; };
  const up = d => bed(d) + d.sleep_minutes + d.awake_minutes;
  const known = list.filter(s => s.items.length);
  const low = Math.floor(Math.min(...known.map(s => meanOf(s, bed))) / 120) * 120, high = Math.ceil(Math.max(...known.map(s => meanOf(s, up))) / 120) * 120;
  const marks = [];
  for (let m = high; m >= low; m -= 120) marks.push(m);
  const y = m => 10 + (m - low) / (high - low) * (H - 34);
  slotChart(parent, perDay(t("web.schedule")), list, {
    marks, y, H, format: hhmm, pick,
    rows: s => [[`${hhmm(meanOf(s, bed))} – ${hhmm(meanOf(s, up))}`, ""], [hours(Math.round(meanOf(s, d => d.sleep_minutes))), t("web.asleep")]],
    draw(root, at, slot) {
      const width = Math.min(14, slot - 4);
      list.forEach((s, i) => {
        if (!s.items.length) return;
        const top = y(meanOf(s, bed));
        svg(root, "rect", { x: at(i, width), y: top, width, height: y(meanOf(s, up)) - top, rx: 4, class: "f1", "pointer-events": "none" });
      });
    },
  });
}

const STAGES = [["awake", "f0"], ["rem", "f3"], ["light", "f2"], ["deep", "f1"]];
function hypnogram(card, night, title) {
  // A device without stages only knows sleep and interruptions.
  const lanes = night.stages === false ? [["asleep", "f1"], ["awake", "f0"]] : STAGES;
  const W = innerWidthOf(card), H = 170, left = 76, row = (H - 30) / lanes.length;
  const root = svg(card, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title });
  const x = s => left + s / night.seconds * (W - left - 6), from = wall(night.start), at = s => iso(new Date(+from + s * 1000), 11, 16);
  lanes.forEach(([stage], i) => {
    svg(root, "text", { x: left - 8, y: row * i + row / 2 + 4, "text-anchor": "end" }, t(`web.${stage}`));
    svg(root, "line", { x1: left, x2: W, y1: row * (i + 1), y2: row * (i + 1), class: i === lanes.length - 1 ? "baseline" : "gridline" });
  });
  const first = (3600 - (+from / 1000) % 3600) % 3600, step = W < 560 ? 7200 : 3600;
  for (let s = first; s < night.seconds; s += step) svg(root, "text", { x: Math.min(x(s), W - 16), y: H - 8, "text-anchor": "middle" }, at(s));
  night.phases.forEach((p, i) => {
    const end = night.phases[i + 1]?.at ?? night.seconds, lane = lanes.findIndex(([stage]) => stage === p.stage);
    if (end <= p.at || lane < 0) return;
    const block = svg(root, "rect", { x: x(p.at), y: row * lane + 6, width: Math.max(1.5, x(end) - x(p.at) - 1), height: row - 12, rx: 2, class: lanes[lane][1] });
    block.addEventListener("pointermove", e => tip(e.clientX, e.clientY, `${at(p.at)} – ${at(end)}`, [[hours(Math.round((end - p.at) / 60)), t(`web.${p.stage}`)]]));
    block.addEventListener("pointerleave", hideTip);
  });
}

function zoneBars(parent, zones) {
  const total = zones.reduce((n, z) => n + z.seconds, 0);
  if (!total) return;
  const card = add(parent, "section", { className: "card" });
  add(card, "h3", { textContent: bare(t("web.zones")) });
  const most = Math.max(...zones.map(z => z.seconds)), grid = add(card, "div", { className: "zones" });
  zones.forEach((z, i) => {
    add(grid, "span", { textContent: t("web.zone", { n: i + 1 }) });
    add(grid, "span", { className: "muted", textContent: `${z.low}–${z.high} bpm` });
    const bar = svg(add(grid, "span"), "svg", { viewBox: "0 0 100 10", preserveAspectRatio: "none", "aria-hidden": "true" });
    svg(bar, "rect", { width: z.seconds / most * 100, height: 10, class: `z${i + 1}` });
    add(grid, "span", { className: "num", textContent: `${clock(z.seconds)} · ${number(100 * z.seconds / total)} %` });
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
let live = null; // the settings on the page come from the watch (true) or from its copy (false); null elsewhere
let devices = [], serial = null, history = EMPTY, current = "overview", request = 0, busy = false;
let weightOpen = false; // the weight view is open inside the Home tab
const HOME_TITLES = {
  night: "web.home_night", night_hr: "web.home_night_hr", night_hrv: "web.home_night_hrv", breathing: "web.breathing",
  balance: "web.balance", activity: "web.home_activity", weight: "web.home_weight",
  session: "web.home_session", week: "web.home_week",
};
const HOME_WIDGETS = Object.keys(HOME_TITLES);

/** Write a value: the words and units are smaller than the digits. */
function figure(box, value) {
  if (!/\d/.test(value)) return box.append(value);
  for (const part of value.split(/(\p{L}[\p{L}\p{M}'’ -]*|%)/u)) if (part) box.append(/^[\p{L}%]/u.test(part) ? add(null, "span", { className: "unit", textContent: part }) : part);
}
function tile(parent, name, value, note) {
  const box = add(parent, "div");
  add(box, "dt", { textContent: name });
  figure(add(box, "dd"), value);
  if (note) add(box, "dd", { className: "note", textContent: note });
}
const empty = (view, key) => add(view, "p", { className: "muted", textContent: t(key) });

// The "Weigh in" button and the follow of the one weigh-in of the whole app.
// The poll stops when the tab, the device or the page changes.
function weighButton(card, state) {
  const row = add(card, "div", { className: "row actions" });
  const button = add(row, "button", { className: "primary", textContent: t("web.weight_weigh") });
  const note = add(row, "p", { className: "muted", role: "status" });
  const mine = request, asked = serial, tab = current;
  let cancel = null, cancelled = false;
  const here = () => mine === request && serial === asked && current === tab && row.isConnected;
  const show = s => {
    state.running = s.running; // "Customize" draws this button again from the same state
    button.hidden = s.running;
    note.textContent = s.running ? t("web.weight_step") : "";
    if (s.running && !cancel) cancel = add(row, "button", { textContent: t("web.weight_cancel"), onclick: () => stop() });
    else if (!s.running && cancel) { cancel.remove(); cancel = null; }
  };
  const stop = async () => {
    cancelled = true;
    try { show((await api(`${base()}/weight`, { weigh: false })).weighing); } catch (e) { say(e.message, true); }
  };
  const follow = async s => {
    while (here()) {
      show(s);
      if (!s.running) break;
      await new Promise(done => setTimeout(done, 1000));
      if (!here()) return;
      try { s = (await api(`${base()}/weight`)).weighing; } catch (e) { return say(e.message, true); }
    }
    if (!here()) return;
    if (s.error) say(s.error, true);
    else if (s.kg != null) { await reload(); say(t("web.weight_saved", { kg: number(s.kg, 1) })); }
    else if (!cancelled) say(t("web.weight_nobody"));
  };
  button.onclick = async () => {
    button.disabled = true;
    cancelled = false;
    say("");
    try {
      const s = (await api(`${base()}/weight`, { weigh: true })).weighing;
      if (here()) follow(s);
    } catch (e) { say(e.message, true); }
    finally { button.disabled = false; }
  };
  show(state);
  if (state.running && here()) follow(state); // a weigh-in started before this page was loaded
}

// The weight card. The scale does not know who stands on it: a weigh-in is started
// from this device and belongs to its person, and a wrong one is easy to remove.
// A change of weight is neither good nor bad: no judgement, no colour.
function weightCard(view, found) {
  if (!found.weights.length && !found.scale) return;
  const card = add(view, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.weight_title") });
  const last = found.weights.at(-1);
  if (last) {
    const tiles = add(card, "dl", { className: "tiles" });
    let note = `${fullDay(last.time)}, ${time(last.time)}`;
    // The difference with the average of the 7 days before it, only with at least 2 weigh-ins there.
    const end = utc(last.time.slice(0, 10));
    const before = found.weights.filter(w => {
      const ago = (end - utc(w.time.slice(0, 10))) / 864e5;
      return ago >= 1 && ago <= 7;
    });
    if (before.length >= 2) {
      const diff = last.kg - mean(before.map(w => w.kg));
      note += " · " + t("web.weight_difference", { value: `${diff > 0 ? "+" : ""}${number(diff, 1)} kg` });
    }
    tile(tiles, t("web.weight_last"), `${number(last.kg, 1)} kg`, note);
  }
  if (found.scale) weighButton(card, found.weighing);
  if (!found.weights.length) return;
  // Several weigh-ins on one day are averaged; the y axis starts at the values, not at 0.
  rangePicker(view, box => {
    const items = found.weights.map(w => ({ date: w.time.slice(0, 10), kg: w.kg }));
    trend(box, t("web.weight_chart"), items, "kg", "kg", t("web.weight_each"), 1);
  });
  const details = add(view, "details", { className: "card" });
  add(details, "summary", { textContent: t("web.weight_history") });
  const remove = async w => {
    if (!confirm(t("web.weight_confirm", { date: fullDay(w.time), kg: number(w.kg, 1) }))) return;
    try {
      await api(`${base()}/weight`, { remove: w.id });
      await reload();
    } catch (e) { say(e.message, true); }
  };
  table(details, [
    { name: t("web.date"), text: true, show: w => `${fullDay(w.time)}, ${time(w.time)}` },
    { name: t("web.weight_kg"), show: w => number(w.kg, 1) },
    { name: "", show: w => add(null, "button", { className: "link", textContent: t("web.weight_remove"), onclick: () => remove(w) }) },
  ], found.weights.slice(-10).toReversed());
}

// -- home page widgets ------------------------------------------------------

// The order and the hidden widgets of the home page, kept in localStorage.
// A damaged or old value must not break the page: unknown names are ignored,
// and a widget that does not know it yet is added at the end.
function loadHomePrefs() {
  const fallback = { order: [...HOME_WIDGETS], hidden: [] };
  let raw;
  try { raw = JSON.parse(localStorage.getItem("home") ?? "null"); } catch { return fallback; }
  if (!raw || typeof raw !== "object") return fallback;
  const order = Array.isArray(raw.order) ? raw.order.filter(n => HOME_WIDGETS.includes(n)) : [];
  for (const name of HOME_WIDGETS) if (!order.includes(name)) order.push(name);
  const hidden = Array.isArray(raw.hidden) ? raw.hidden.filter(n => HOME_WIDGETS.includes(n)) : [];
  return { order, hidden };
}
function saveHomePrefs(prefs) {
  try { localStorage.setItem("home", JSON.stringify(prefs)); } catch { /* private mode: the page still works */ }
}

// One widget: a small title that holds a real button stretched over the card,
// one large value, a small drawing, one line of note. The button opens the detail.
function widgetCard(grid, name, value, note, onopen, hasChart = true) {
  const card = add(grid, "section", { className: "card widget" });
  card.dataset.name = name;
  const title = add(card, "h3", { className: "widget-title" });
  add(title, "button", { className: "widget-link", textContent: t(HOME_TITLES[name]), onclick: () => { if (!customizing) onopen(); } });
  figure(add(card, "p", { className: "widget-value" }), value);
  const chart = hasChart ? add(card, "div", { className: "widget-chart" }) : null;
  if (note) add(card, "p", { className: "widget-note muted", textContent: note });
  return { card, chart };
}

/** One icon: a few strokes in a 24x24 box. */
function icon(parent, d, className = "") {
  const root = svg(parent, "svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: className });
  svg(root, "path", { d });
  return root;
}

// The width of a drawing on screen: its box has no padding, unlike a card.
const widgetWidth = box => Math.max(120, box.clientWidth);

// The phases of the last night as blocks on 4 levels with their names, the hours below,
// or sleep and interruptions when the device does not know the stages.
function nightWidgetSvg(box, night, label) {
  const W = widgetWidth(box), H = Math.max(150, Math.min(210, box.clientHeight)), left = W > 340 ? 74 : 0;
  const lanes = night.stages === false ? [["asleep", "f1"], ["awake", "f0"]] : STAGES;
  const row = (H - 22) / lanes.length;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  const x = s => left + s / night.seconds * (W - left);
  lanes.forEach(([stage], i) => {
    svg(root, "line", { x1: left, x2: W, y1: row * (i + .5), y2: row * (i + .5), class: "gridline" });
    if (left) svg(root, "text", { x: 0, y: row * (i + .5) + 4 }, t(`web.${stage}`));
  });
  const blocks = svg(root, "g", { class: "wipe" });
  night.phases.forEach((p, i) => {
    const end = night.phases[i + 1]?.at ?? night.seconds;
    const lane = lanes.findIndex(([stage]) => stage === p.stage);
    if (end <= p.at || lane < 0) return;
    const height = Math.min(26, row - 8);
    svg(blocks, "rect", {
      x: x(p.at).toFixed(1), y: (row * (lane + .5) - height / 2).toFixed(1),
      width: Math.max(1.5, x(end) - x(p.at) - .5).toFixed(1), height: height.toFixed(1),
      rx: 3, class: lanes[lane][1],
    });
  });
  svg(root, "text", { x: left, y: H - 2 }, night.start);
  svg(root, "text", { x: W, y: H - 2, "text-anchor": "end" }, night.end);
}

/** How long each stage lasted, with its colour: the legend of the drawing at the same time. */
function nightShares(card, night) {
  if (night.stages === false) return;
  const list = add(card, "dl", { className: "shares" });
  for (const [stage, fill] of STAGES.toReversed()) {
    const seconds = night.phases.reduce((sum, p, i) => sum + (p.stage === stage ? (night.phases[i + 1]?.at ?? night.seconds) - p.at : 0), 0);
    const box = add(list, "div");
    svg(svg(box, "svg", { viewBox: "0 0 10 10", "aria-hidden": "true" }), "circle", { cx: 5, cy: 5, r: 5, class: fill });
    add(box, "dt", { textContent: t(`web.${stage}`) });
    add(box, "dd", { textContent: seconds < 3570 ? `${Math.round(seconds / 60)} min` : hours(Math.round(seconds / 60)) });
  }
}

/** Where the last value stands in the usual range: shown while there are too few recent nights for a line. */
function rangeGauge(box, metric, label) {
  const { low, high, value } = metric, room = Math.max(high - low, 1) * .6;
  const from = Math.min(low, value) - room, to = Math.max(high, value) + room;
  const place = v => `${((v - from) / (to - from) * 100).toFixed(1)}%`;
  const gauge = add(box, "div", { className: "gauge", role: "img", "aria-label": label });
  const usual = add(gauge, "span", { className: "usual" });
  usual.style.left = place(low);
  usual.style.right = `${(100 - parseFloat(place(high))).toFixed(1)}%`;
  add(gauge, "span", { className: "here" }).style.left = place(value);
}

// A line over 14 days, the band that holds 8 of 10 past nights behind it,
// a dot on the last value, and a break where a day is missing.
function metricWidgetSvg(box, metric, label) {
  const W = widgetWidth(box), H = 56, pad = 4;
  const values = metric.series.map(s => s.value);
  const known = values.filter(v => v != null);
  if (known.length < 4 && metric.low != null) return rangeGauge(box, metric, label);
  if (known.length < 2) return; // the value is already written
  const seen = [...known, metric.low, metric.high].filter(v => v != null);
  const lo = Math.min(...seen), hi = Math.max(...seen);
  const x = i => pad + i / (values.length - 1 || 1) * (W - 2 * pad);
  const y = v => H - pad - (v - lo) / (hi - lo || 1) * (H - 2 * pad);
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  if (metric.low != null && metric.high != null)
    svg(root, "rect", {
      x: pad, y: y(metric.high).toFixed(1), width: W - 2 * pad,
      height: Math.max(1, y(metric.low) - y(metric.high)).toFixed(1), class: "range",
    });
  let d = "", pen = false;
  values.forEach((v, i) => {
    if (v == null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
    pen = true;
  });
  svg(root, "path", { d, class: "line", pathLength: 1 });
  const last = values.at(-1);
  if (last != null) svg(root, "circle", { cx: x(values.length - 1).toFixed(1), cy: y(last).toFixed(1), r: 4, class: "dot" });
}

// One bar a night above or below zero, the usual level of the person.
function balanceWidgetSvg(box, balance, label) {
  const W = widgetWidth(box), H = 56, middle = H / 2, slot = W / balance.series.length;
  const most = Math.max(10, ...balance.series.map(s => Math.abs(s.value ?? 0)));
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  svg(root, "line", { x1: 0, x2: W, y1: middle, y2: middle, class: "baseline" });
  balance.series.forEach(({ value }, i) => {
    if (value == null) return;
    const h = Math.max(2, Math.abs(value) / most * (middle - 2));
    svg(root, "rect", {
      x: (i * slot + 1).toFixed(1), y: (value > 0 ? middle - h : middle).toFixed(1),
      width: (slot - 2).toFixed(1), height: h.toFixed(1), rx: 2, class: i === balance.series.length - 1 ? "f1" : "f0",
    });
  });
}

// Seven bars of steps with the first letter of their day, the last one (today or the last day) stronger.
function activityWidgetSvg(box, activity, label) {
  const W = widgetWidth(box), H = 76, foot = 16;
  const values = activity.series.map(s => s.value ?? 0);
  const most = Math.max(...values, 1), slot = W / values.length, width = Math.min(26, slot - 4);
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  activity.series.forEach((s, i) => {
    svg(root, "text", { x: ((i + .5) * slot).toFixed(1), y: H - 1, "text-anchor": "middle" },
      utc(s.date).toLocaleDateString(lang, { weekday: "narrow", timeZone: "UTC" }));
    if (s.value == null) return; // not known is not zero
    const h = Math.max(3, values[i] / most * (H - foot)), last = i === values.length - 1;
    svg(root, "rect", {
      x: ((i + .5) * slot - width / 2).toFixed(1), y: (H - foot - h).toFixed(1),
      width: width.toFixed(1), height: h.toFixed(1), rx: Math.min(4, h / 2), class: `grow ${last ? "f1" : "f0"}`,
    });
  });
}

// The daily averages of the last 30 days before the last weigh-in, at their place in time.
function weightWidgetSvg(box, weight, label) {
  const W = widgetWidth(box), H = 56, pad = 5, points = weight.series;
  const values = points.map(p => p.value), lo = Math.min(...values), hi = Math.max(...values);
  const end = utc(points.at(-1).date), first = utc(points[0].date), span = end - first || 1;
  const x = p => points.length > 1 ? pad + (utc(p.date) - first) / span * (W - 2 * pad) : W / 2;
  const y = v => hi > lo ? H - pad - (v - lo) / (hi - lo) * (H - 2 * pad) : H / 2;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(p).toFixed(1)} ${y(p.value).toFixed(1)}`).join("");
  if (points.length > 1) svg(root, "path", { d, class: "line", pathLength: 1 });
  svg(root, "circle", { cx: x(points.at(-1)).toFixed(1), cy: y(values.at(-1)).toFixed(1), r: 4, class: "dot" });
}

// The outline of the track, in a box that keeps its proportions.
function sessionWidgetSvg(box, session, label) {
  if (!session.track?.length) return;
  const W = widgetWidth(box), H = 84, pad = 4;
  const side = Math.min(W, H) - 2 * pad;
  const ox = (W - side) / 2, oy = (H - side) / 2;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  const d = session.track.map((p, i) =>
    (i ? "L" : "M") + (ox + p[0] * side).toFixed(1) + " " + (oy + p[1] * side).toFixed(1)).join("");
  svg(root, "path", { d, class: "line", pathLength: 1 });
}

// This week next to the previous one up to the same weekday: two bars of time.
function weekWidgetSvg(box, week, label) {
  const W = widgetWidth(box), H = 40, pad = 4;
  const most = Math.max(week.seconds, week.before_seconds, 1);
  const bar = (H - 3 * pad) / 2;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  svg(root, "rect", { x: pad, y: pad, width: (week.seconds / most * (W - 2 * pad)).toFixed(1), height: bar.toFixed(1), rx: 2, class: "f1" });
  svg(root, "rect", { x: pad, y: (2 * pad + bar).toFixed(1), width: (week.before_seconds / most * (W - 2 * pad)).toFixed(1), height: bar.toFixed(1), rx: 2, class: "f0" });
}

// The date of a value that is not from today, so that old data never looks new.
const older = (home, date) => date === home.today ? [] : [day(date)];

// Build one widget from the /home data. Nothing is added when there is no data.
// The drawings go to `later`: their width is known only once every widget is in the grid.
function buildWidget(grid, name, home, kept, later) {
  if (name === "night" && home.night) {
    const n = home.night;
    const value = hours(n.minutes);
    // Asleep, then in bed: the two are easily taken for each other.
    const note = [...older(home, n.date), t("web.home_in_bed", { bed: hours(n.minutes + n.awake), awake: n.awake })].join(" · ");
    const { card, chart } = widgetCard(grid, name, value, "", () => select("sleep"));
    card.classList.add("big");
    chart.before(add(null, "p", { className: "widget-note muted", textContent: note }));
    nightShares(card, n);
    later.push(() => nightWidgetSvg(chart, n, `${t("web.home_night")}: ${value}, ${n.start} – ${n.end}`));
  }
  if (name === "night_hr" && home.night_hr) {
    const m = home.night_hr;
    const value = `${number(m.value)} bpm`;
    const note = [...older(home, m.date), m.low != null ? t("web.home_band", { low: number(m.low), high: number(m.high) }) : t("web.home_nights_known", { n: m.count })].join(" · ");
    const { chart } = widgetCard(grid, name, value, note, () => select("sleep"));
    later.push(() => metricWidgetSvg(chart, m, `${t("web.home_night_hr")}: ${value}`));
  }
  if (name === "night_hrv" && home.night_hrv) {
    const m = home.night_hrv;
    const value = `${number(m.value)} ms`;
    const note = [...older(home, m.date), m.low != null ? t("web.home_band", { low: number(m.low), high: number(m.high) }) : t("web.home_nights_known", { n: m.count })].join(" · ");
    const { chart } = widgetCard(grid, name, value, note, () => select("sleep"));
    later.push(() => metricWidgetSvg(chart, m, `${t("web.home_night_hrv")}: ${value}`));
  }
  if (name === "breathing" && home.breathing) {
    const m = home.breathing;
    const value = t("web.per_minute", { value: number(m.value, 1) });
    const note = [...older(home, m.date), m.low != null ? t("web.home_band", { low: number(m.low, 1), high: number(m.high, 1) }) : t("web.home_nights_known", { n: m.count })].join(" · ");
    const { chart } = widgetCard(grid, name, value, note, () => select("sleep"));
    later.push(() => metricWidgetSvg(chart, m, `${t("web.breathing")}: ${value}`));
  }
  if (name === "balance" && home.balance) {
    const b = home.balance, value = signed1(b.value);
    const note = [...older(home, b.date), t(b.value == null ? "web.balance_none" : "web.balance_zero")].join(" · ");
    const { chart } = widgetCard(grid, name, value, note, () => select("sleep"));
    if (b.series.some(s => s.value != null)) later.push(() => balanceWidgetSvg(chart, b, `${t("web.balance")}: ${value}`));
  }
  if (name === "activity" && home.activity) {
    const a = home.activity;
    const value = `${number(a.steps)} ${t("web.steps").toLowerCase()}`;
    const parts = older(home, a.date);
    if (a.active != null) parts.push(t("web.home_active_minutes", { n: a.active }));
    if (a.today) parts.push(t("web.home_so_far"));
    if (a.usual != null) parts.push(t("web.usual", { value: number(a.usual) }));
    const { chart } = widgetCard(grid, name, value, parts.join(" · "), () => select("activity"));
    later.push(() => activityWidgetSvg(chart, a, `${t("web.home_activity")}: ${value}`));
  }
  if (name === "weight" && (home.weight || kept.scale)) {
    const w = home.weight;
    const value = w ? `${number(w.kg, 1)} kg` : "–";
    const note = w ? fullDay(w.time) : "";
    const { card, chart } = widgetCard(grid, name, value, note, () => open(() => showWeight($("view"))), !!w);
    if (w?.series.length) later.push(() => weightWidgetSvg(chart, w, `${t("web.home_weight")}: ${value}`));
    if (kept.scale) weighButton(card, kept.weighing);
  }
  if (name === "session" && home.session) {
    const s = home.session;
    const value = s.distance ? `${number(s.distance / 1000, 2)} km` : clock(s.duration);
    const note = `${s.title}, ${fullDay(s.start)}, ${clock(s.duration)}`;
    const target = history.sessions.find(x => x.id === s.id);
    const { chart } = widgetCard(grid, name, value, note, () => {
      if (target) { mark("sessions"); open(() => showSession($("view"), target)); }
      else select("sessions");
    }, !!s.track?.length);
    if (chart) later.push(() => sessionWidgetSvg(chart, s, `${t("web.home_session")}: ${value}`));
  }
  if (name === "week" && home.session) {
    const w = home.week;
    const value = t("web.sessions_count", { n: w.sessions }), spent = seconds => hours(Math.round(seconds / 60));
    const before = t("web.home_week_before", {
      sessions: t("web.sessions_count", { n: w.before_sessions }),
      time: spent(w.before_seconds),
    });
    const note = `${spent(w.seconds)} · ${before}`;
    const { chart } = widgetCard(grid, name, value, note, () => select("report"));
    later.push(() => weekWidgetSvg(chart, w, `${t("web.home_week")}: ${value}, ${spent(w.seconds)}`));
  }
}

let customizing = false; // the widgets are being arranged: a press on one does not open it

function renderWidgets(grid, home, kept) {
  grid.replaceChildren();
  const prefs = loadHomePrefs(), later = [];
  for (const name of prefs.order) if (!prefs.hidden.includes(name)) buildWidget(grid, name, home, kept, later);
  later.forEach(draw => draw());
}

/** The widgets and their "Customize" mode. They move with the mouse at any time. */
function showWidgets(view, home, kept) {
  const bar = add(view, "div", { className: "widget-bar" });
  add(bar, "h2", { textContent: t("web.home_widgets") });
  const help = add(bar, "p", { className: "muted small", textContent: t("web.home_move"), hidden: true });
  const reset = add(bar, "button", { textContent: t("web.home_reset"), hidden: true });
  const toggle = add(bar, "button", { textContent: t("web.home_customize") });
  const tray = add(view, "div", { className: "widget-tray", hidden: true });
  const grid = add(view, "div", { className: "widget-grid" });
  customizing = false;

  const draw = () => {
    renderWidgets(grid, home, kept);
    grid.classList.toggle("editing", customizing);
    help.hidden = reset.hidden = !customizing;
    toggle.textContent = t(customizing ? "web.home_done" : "web.home_customize");
    toggle.classList.toggle("primary", customizing);
    const { hidden } = loadHomePrefs();
    tray.hidden = !customizing || !hidden.length;
    tray.replaceChildren(add(null, "span", { className: "muted small", textContent: t("web.home_hidden") }));
    for (const name of hidden) add(tray, "button", { textContent: `+ ${t(HOME_TITLES[name])}`, onclick: () => keep(name, false) });
    // Drawn once: a card that changes place in the page would play its drawing again.
    grid.classList.remove("settled");
    setTimeout(() => grid.classList.add("settled"), 1600);
    if (!customizing) return;
    for (const card of grid.children) {
      const { name } = card.dataset, label = `${t("web.home_hide")}: ${t(HOME_TITLES[name])}`;
      add(card, "button", { className: "widget-hide", textContent: "✕", title: label, "aria-label": label, onclick: () => keep(name, true) });
    }
  };
  const keep = (name, hide) => {
    const prefs = loadHomePrefs();
    prefs.hidden = hide ? [...prefs.hidden, name] : prefs.hidden.filter(n => n !== name);
    saveHomePrefs(prefs);
    draw();
    toggle.focus(); // the button that was used is gone
  };
  toggle.onclick = () => { customizing = !customizing; draw(); };
  reset.onclick = () => {
    try { localStorage.removeItem("home"); } catch { /* ignore */ }
    draw();
  };
  grid.addEventListener("pointermove", e => {
    const card = e.target.closest?.(".widget"), box = card?.getBoundingClientRect();
    card?.style.setProperty("--mx", `${e.clientX - box.left}px`);
    card?.style.setProperty("--my", `${e.clientY - box.top}px`);
  });
  arrange(grid, {
    editing: () => customizing,
    describe: (name, position, total) => t("web.home_moved", { name: t(HOME_TITLES[name]), position, total }),
    onchange: names => {
      // The widgets that are hidden or have no data keep their place in the list.
      const prefs = loadHomePrefs(), moved = [...names];
      prefs.order = prefs.order.map(name => names.includes(name) ? moved.shift() : name);
      saveHomePrefs(prefs);
    },
  });
  draw();
}

// The weight view: the weight card of the whole app, with a way back to the home page.
async function showWeight(view) {
  weightOpen = true;
  const mine = request;
  let kept;
  try { kept = await api(`${base()}/weight`); } catch (e) { return say(e.message, true); }
  if (mine !== request) return;
  const top = add(view, "div", { className: "row" });
  add(top, "button", {
    textContent: t("web.home_back"),
    onclick: () => { weightOpen = false; select("overview"); },
  });
  weightCard(view, kept);
}

async function showOverview(view) {
  const mine = request;
  const [found, kept, home] = await Promise.all([
    api(`${base()}/overview`), api(`${base()}/weight`), api(`${base()}/home`),
  ]);
  if (mine !== request) return;

  // The sentences about the last night are the title of the page; the copy is next to them.
  const hero = add(view, "div", { className: "hero" }), words = add(hero, "div");
  const dateLine = add(words, "p", { className: "hero-date", textContent: longDay(home.today) });
  if (home.last && home.last < home.today)
    dateLine.textContent += " · " + t("web.home_last_data", { date: fullDay(home.last) });
  // One sentence is large, what follows it is not.
  home.sentences.flatMap(text => text.split(/(?<=\.) (?=\p{Lu})/u)).forEach((sentence, i) => add(words, "p", { className: i ? "hero-next" : "hero-first", textContent: sentence }));
  const copy = add(hero, "div", { className: "hero-sync" });
  orb(add(copy, "button", { className: "orb", onclick: startSync }));
  add(copy, "p", { id: "sync-hint" });
  showSync();

  if (localStorage.getItem("assistant") !== "off") showAssistant(view);
  showWidgets(view, home, kept);

  view = add(view, "div", { className: "home-lists" });
  if (found.advice.length) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: t("web.advice") });
    const list = add(card, "ul", { className: "advice" });
    for (const a of found.advice) {
      const item = add(list, "li", { className: a.level });
      add(item, "strong", { textContent: t(`web.level.${a.level}`) });
      const text = add(item, "p", { textContent: a.text + " " });
      if (a.source) add(text, "a", { href: a.source, target: "_blank", rel: "noreferrer", textContent: t("web.source") });
    }
    add(card, "p", { className: "muted small", textContent: t("web.advice_note") });
  }
  const unusual = found.unusual;
  const messages = [
    ...unusual.items.map(item => item.text),
    ...(unusual.none ? [unusual.none] : []),
    ...unusual.few.map(entry => entry.text),
  ];
  if (messages.length) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: unusual.title });
    const list = add(card, "ul", { className: "advice" });
    for (const text of messages) add(add(list, "li"), "p", { textContent: text });
    add(card, "p", { className: "muted small", textContent: unusual.note });
  }
  const shown = { sleep: ["web.sleep_average", v => hours(Math.round(v))], night_hr: ["web.night_hr", v => `${number(v)} bpm`], night_hrv: ["web.hrv", v => `${number(v)} ms`], steps: ["web.steps_average", v => number(v)], active: ["web.active_average", v => number(v)] };
  const averages = Object.entries(shown).filter(([name]) => found.averages[name]?.recent != null);
  if (averages.length) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: t("web.averages") });
    const tiles = add(card, "dl", { className: "tiles" });
    for (const [name, [label, show]] of averages) {
      const a = found.averages[name];
      tile(tiles, bare(t(label)), show(a.recent), [a.usual != null && t("web.usual", { value: show(a.usual) }), t("web.until", { n: a.count, date: day(a.end) })].filter(Boolean).join(" · "));
    }
  }
  const { sports, days } = found.records;
  if (!Object.keys(sports).length && !Object.keys(days).length) return;
  const card = add(view, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.records") });
  const best = (tiles, name, value, r) => {
    tile(tiles, name, value, fullDay(r.date));
    const s = r.id && history.sessions.find(x => x.id === r.id);
    if (s) tiles.lastChild.lastChild.replaceChildren(add(null, "button", { className: "link", textContent: fullDay(r.date), onclick: () => { mark("sessions"); open(() => showSession($("view"), s)); } }));
  };
  if (Object.keys(days).length) {
    const tiles = add(card, "dl", { className: "tiles" });
    if (days.steps) best(tiles, t("web.most_steps"), number(days.steps.value), days.steps);
    if (days.sleep) best(tiles, t("web.longest_night"), hours(days.sleep.value), days.sleep);
  }
  for (const [sport, kept] of Object.entries(sports)) {
    add(card, "h4", { textContent: `${sport} · ${t("web.sessions_count", { n: kept.count })}` });
    const tiles = add(card, "dl", { className: "tiles" }), { distance, duration, ascent } = kept.best;
    if (distance) best(tiles, t("web.longest_distance"), `${number(distance.value / 1000, 2)} km`, distance);
    if (duration) best(tiles, t("web.longest_duration"), clock(duration.value), duration);
    if (ascent) best(tiles, t("web.highest_ascent"), `${number(ascent.value)} m`, ascent);
    for (const [meters, r] of Object.entries(kept.efforts)) best(tiles, t("web.fastest", { distance: `${number(meters / 1000, meters % 1000 ? 1 : 0)} km` }), clock(r.value), r);
  }
}

function showSleep(view) {
  const nights = history.days.filter(d => d.sleep_minutes != null);
  if (!nights.length) return empty(view, "web.no_nights");
  // Devices that only record activity classes have no stages: sleep and interruptions only.
  const staged = nights.some(d => d.deep_minutes != null || d.light_minutes != null || d.rem_minutes != null);
  const card = add(null, "section", { className: "card" });
  const head = add(card, "div", { className: "row spread" }), title = add(head, "h3");
  const list = add(head, "select", { "aria-label": t("web.choose_night") });
  nights.toReversed().forEach(d => add(list, "option", { value: d.date, textContent: fullDay(d.date) }));
  const body = add(card, "div");
  const pick = async date => {
    const mine = request, d = nights.find(n => n.date === date);
    list.value = date;
    title.textContent = t("web.night_of", { date: fullDay(date) });
    let night;
    try { night = await api(`${base()}/night/${date}`); } catch (e) { return say(e.message, true); }
    if (mine !== request || list.value !== date) return;
    body.replaceChildren();
    const tiles = add(body, "dl", { className: "tiles" });
    tile(tiles, t("web.asleep"), hours(d.sleep_minutes));
    tile(tiles, t("web.night"), `${d.sleep_start} – ${d.sleep_end}`);
    tile(tiles, t("web.efficiency"), `${number(100 * d.sleep_minutes / (d.sleep_minutes + d.awake_minutes || 1))} %`);
    tile(tiles, t("web.night_hr"), d.night_hr == null ? "–" : `${number(d.night_hr)} bpm`);
    tile(tiles, bare(t("web.hrv")), d.night_hrv == null ? "–" : `${number(d.night_hrv)} ms`);
    if (d.night_breathing != null) tile(tiles, t("web.breathing"), t("web.per_minute", { value: number(d.night_breathing, 1) }));
    if (d.night_balance != null) tile(tiles, t("web.balance"), signed1(d.night_balance));
    if (night.phases.length) hypnogram(body, night, title.textContent);
  };
  list.onchange = () => pick(list.value);
  view.append(card);
  pick(nights.at(-1).date);

  rangePicker(view, box => {
    schedule(box, nights, date => { pick(date); card.scrollIntoView({ block: "nearest" }); });
    const slotList = slots(nights);
    const stage = (key, fill) => ({ name: t(`web.${key}`), fill, value: s => (meanOf(s, d => d[`${key}_minutes`]) ?? 0) / 60, show: s => hours(Math.round(meanOf(s, d => d[`${key}_minutes`]))) });
    if (staged) {
      bars(box, perDay(t("web.stages")), slotList, [stage("deep", "f1"), stage("light", "f2"), stage("rem", "f3")]);
      add(box, "p", { className: "muted small", textContent: t("web.stages_note") });
    } else {
      bars(box, perDay(t("web.sleep")), slotList, [stage("sleep", "f1"), stage("awake", "f0")]);
      add(box, "p", { className: "muted small", textContent: t("web.no_stages") });
    }
    trend(box, t("web.night_hr_chart"), nights, "night_hr", "bpm");
    trend(box, t("web.hrv_chart"), nights, "night_hrv", "ms");
    trend(box, t("web.breathing_chart"), nights, "night_breathing", "", undefined, 1);
    if (nights.some(d => d.night_balance != null)) {
      trend(box, t("web.balance_chart"), nights, "night_balance", "", undefined, 1);
      add(box, "p", { className: "muted small", textContent: t("web.balance_note") });
    }
  });
  const details = add(view, "details", { className: "card" });
  add(details, "summary", { textContent: t("web.table") });
  const columns = [
    { name: t("web.date"), text: true, show: d => fullDay(d.date) },
    { name: t("web.night"), show: d => `${d.sleep_start} – ${d.sleep_end}` },
    { name: t("web.asleep"), show: d => hours(d.sleep_minutes) },
  ];
  if (staged) columns.push(
    { name: t("web.deep"), show: d => hours(d.deep_minutes) },
    { name: t("web.light"), show: d => hours(d.light_minutes) },
    { name: t("web.rem"), show: d => hours(d.rem_minutes) },
  );
  columns.push(
    { name: t("web.awake"), show: d => hours(d.awake_minutes) },
    { name: t("web.night_hr"), show: d => number(d.night_hr) },
    { name: t("web.hrv"), show: d => number(d.night_hrv) },
  );
  table(details, columns, nights.toReversed());
}

// The heart rate over a day, in 5-minute slots, with the expected range when it was asked for.
function heartChart(card, title, day, range) {
  const { values } = day, known = values.filter(v => v != null);
  const seen = [...known, ...(range ? [...range.low, ...range.high].filter(v => v != null) : [])];
  const W = innerWidthOf(card), H = 220, left = 40, marks = ticks(Math.min(...seen), Math.max(...seen));
  const low = marks[0], high = marks.at(-1), at = i => hhmm(i * 5);
  const x = i => left + i / values.length * (W - left - 6), y = v => H - 24 - (v - low) / (high - low) * (H - 34);
  const root = frame(card, title, W, H, marks, y, left);
  const step = W < 560 ? 6 : 3;
  for (let h = 0; h <= 24; h += step) svg(root, "text", { x: x(h * 12), y: H - 6, "text-anchor": h ? h === 24 ? "end" : "middle" : "start" }, h === 24 ? "24:00" : at(h * 12));
  if (range) {
    let from = 0;
    while (from < values.length) {
      if (range.low[from] == null) { from++; continue; }
      let to = from;
      while (to + 1 < values.length && range.low[to + 1] != null) to++;
      const slots = Array.from({ length: to - from + 1 }, (_, i) => from + i);
      const point = (i, v) => `${x(i + .5).toFixed(1)} ${y(v).toFixed(1)}`;
      svg(root, "path", { class: "range", d: `M${[...slots.map(i => point(i, range.high[i])), ...slots.reverse().map(i => point(i, range.low[i]))].join("L")}Z` });
      from = to + 1;
    }
  }
  // One missing slot is bridged; a longer gap stays a gap, and a value alone is a dot.
  let d = "", before = null;
  values.forEach((v, i) => {
    if (v == null) return;
    const joined = before != null && i - before <= 2;
    d += `${joined ? "L" : "M"}${x(i + .5).toFixed(1)} ${y(v).toFixed(1)}`;
    if (!joined && values[i + 1] == null && values[i + 2] == null) svg(root, "circle", { cx: x(i + .5), cy: y(v), r: 2, class: "f1" });
    before = i;
  });
  svg(root, "path", { d, class: "line" });
  const cross = svg(root, "line", { y1: 8, y2: H - 24, class: "cross", visibility: "hidden" });
  root.addEventListener("pointermove", e => {
    const box = root.getBoundingClientRect();
    const i = Math.min(values.length - 1, Math.max(0, Math.floor(((e.clientX - box.left) / box.width * W - left) / (W - left - 6) * values.length)));
    cross.setAttribute("x1", x(i + .5)); cross.setAttribute("x2", x(i + .5)); cross.setAttribute("visibility", "visible");
    const rows = [[values[i] == null ? "–" : `${number(values[i])} bpm`, t("web.heart_measured")]];
    if (range?.low[i] != null) rows.push([t("web.heart_range", { low: number(range.low[i]), high: number(range.high[i]) }), t("web.heart_expected")]);
    tip(e.clientX, e.clientY, `${at(i)} – ${at(i + 1)}`, rows);
  });
  root.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
}

async function heartCard(view) {
  const mine = request, found = await api(`${base()}/heart`);
  if (mine !== request || !found.days.length) return;
  const card = add(null, "section", { className: "card" });
  const head = add(card, "div", { className: "row spread" }), title = add(head, "h3");
  const list = add(head, "select", { className: "heart-day", "aria-label": t("web.heart_choose") });
  found.days.forEach(d => add(list, "option", { value: d.date, textContent: `${fullDay(d.date)} · ${number(d.known / 12)} h` }));
  const body = add(card, "div");
  const pick = async date => {
    list.value = date;
    title.textContent = t("web.heart_title", { day: fullDay(date) });
    let day;
    try { day = await api(`${base()}/heart/${date}`); } catch (e) { return say(e.message, true); }
    const here = () => mine === request && list.value === date;
    if (!here()) return;
    body.replaceChildren();
    const tiles = add(body, "dl", { className: "tiles" });
    tile(tiles, t("web.heart_lowest"), day.low ? `${number(day.low.value)} bpm` : "–", day.low?.time);
    tile(tiles, t("web.heart_highest"), day.high ? `${number(day.high.value)} bpm` : "–", day.high?.time);
    tile(tiles, t("web.heart_measured"), t("web.heart_hours", { hours: number(day.known / 12) }));
    const chart = add(body, "div");
    if (day.known) heartChart(chart, title.textContent, day);
    add(body, "p", { className: "muted small", textContent: t("web.heart_note") });
    if (!found.expected || !day.known) return;
    const ask = add(body, "button", { type: "button", textContent: t("web.heart_show_expected") });
    const said = add(body, "p", { className: "muted small", role: "status" });
    ask.onclick = async () => {
      ask.disabled = true;
      said.textContent = t("web.heart_computing");
      let range;
      try { range = await api(`${base()}/heart/${date}/expected`); } catch (e) {
        ask.disabled = false;
        said.textContent = e.message;
        return;
      }
      if (!here()) return;
      ask.remove();
      if (!range.compared) { said.textContent = t("web.heart_not_enough"); return; }
      chart.replaceChildren();
      heartChart(chart, title.textContent, day, range);
      said.textContent = t("web.heart_inside", { n: number(range.inside), compared: number(range.compared) });
    };
  };
  list.onchange = () => pick(list.value);
  view.prepend(card);
  await pick((found.days.find(d => d.known >= 12) ?? found.days[0]).date);
}

const WORN = 600; // same as in trends.py
async function showActivity(view) {
  await heartCard(view);
  const moved = history.days.filter(d => d.steps || d.worn_minutes);
  if (!moved.length) return view.children.length || empty(view, "web.empty");
  rangePicker(view, box => {
    const list = slots(moved);
    // Averages leave out days when the watch was hardly worn; a single day shows what there is.
    const value = (s, f) => meanOf(range === "days" ? s : { items: s.items.filter(d => d.worn_minutes >= WORN) }, f);
    bars(box, perDay(t("web.steps")), list, [{ name: t("web.steps"), fill: "f1", value: s => value(s, d => d.steps) ?? 0, show: s => number(value(s, d => d.steps)) }]);
    const minutes = (key, fill) => ({ name: t(`web.${key}`), fill, value: s => value(s, d => d[`${key}_minutes`]) ?? 0, show: s => number(value(s, d => d[`${key}_minutes`])) });
    if (moved.some(d => d.moderate_minutes || d.vigorous_minutes)) bars(box, perDay(t("web.active_chart")), list, [minutes("moderate", "f1"), minutes("vigorous", "f2")], 180);
    add(box, "p", { className: "muted small", textContent: t("web.not_worn") });
  });
  const details = add(view, "details", { className: "card" });
  add(details, "summary", { textContent: t("web.table") });
  table(details, [
    { name: t("web.date"), text: true, show: d => fullDay(d.date) },
    { name: t("web.steps"), show: d => number(d.steps) },
    { name: t("web.distance"), show: d => d.distance == null ? "–" : `${number(d.distance / 1000, 1)} km` },
    { name: t("web.calories"), show: d => number(d.calories) },
    { name: t("web.moderate"), show: d => number(d.moderate_minutes) },
    { name: t("web.vigorous"), show: d => number(d.vigorous_minutes) },
    { name: t("web.worn"), show: d => hours(d.worn_minutes) },
  ], moved.toReversed());
}

function showSessions(view) {
  if (!history.sessions.length) return empty(view, "web.empty");
  const timed = history.sessions.filter(s => s.zones.length).map(s => ({ ...s, date: s.start.slice(0, 10) })).reverse();
  if (timed.length) rangePicker(view, box => {
    const list = slots(timed).map(s => ({ ...s, sum: true }));
    const minutes = (s, i) => s.items.reduce((n, x) => n + (x.zones[i]?.seconds ?? 0), 0) / 60;
    bars(box, t("web.zones"), list, [0, 1, 2, 3, 4].map(i => ({ name: t("web.zone", { n: i + 1 }), fill: `z${i + 1}`, value: s => minutes(s, i), show: s => number(minutes(s, i)) })));
  });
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
  const climbed = key => detail.exercises.some(e => e[key] != null) ? `${number(detail.exercises.reduce((n, e) => n + (e[key] ?? 0), 0))} m` : "–";
  tile(tiles, t("web.duration"), clock(s.duration));
  tile(tiles, t("web.distance"), `${number(s.distance / 1000, 2)} km`);
  tile(tiles, t("web.avg_hr"), number(s.hr_avg));
  tile(tiles, t("web.max_hr"), number(s.hr_max));
  tile(tiles, t("web.ascent"), climbed("ascent"));
  tile(tiles, t("web.descent"), climbed("descent"));
  tile(tiles, t("web.calories"), number(s.calories));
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
    zoneBars(left.isConnected ? left : right, e.zones);
  }
}

// -- routes ----------------------------------------------------------------

const cos = lat => Math.cos(lat * Math.PI / 180);
/** The route seen from above, then its altitudes when the file has them. */
function routeMap(parent, route) {
  const lat = route.points[0]?.[0] ?? 0, first = route.points[0]?.[1] ?? 0;
  // From the first longitude, so that a route across the 180th meridian stays in one piece.
  const px = route.points.map(p => ((p[1] - first + 540) % 360 - 180) * cos(lat)), py = route.points.map(p => -p[0]);
  const x0 = Math.min(...px), y0 = Math.min(...py), w = Math.max(...px) - x0, h = Math.max(...py) - y0;
  const W = 320, H = 200, pad = 14, k = Math.min((W - 2 * pad) / (w || 1e-9), (H - 2 * pad) / (h || 1e-9));
  const at = i => [(W - w * k) / 2 + (px[i] - x0) * k, (H - h * k) / 2 + (py[i] - y0) * k];
  const root = svg(parent, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": route.name, class: "route-map" });
  svg(root, "path", { d: px.map((_, i) => (i ? "L" : "M") + at(i).map(v => v.toFixed(1)).join(" ")).join(""), class: "line" });
  const [sx, sy] = at(0), [ex, ey] = at(px.length - 1);
  svg(root, "circle", { cx: ex, cy: ey, r: 4, class: "route-end" });
  svg(root, "circle", { cx: sx, cy: sy, r: 5, class: "end" });
  const heights = route.points.filter(p => p[2] != null).map(p => p[2]);
  if (new Set(heights).size < 2) return; // unknown altitudes come back from the watch as zeros
  const low = Math.min(...heights), high = Math.max(...heights, low + 20), P = 46;
  const profile = svg(parent, "svg", { viewBox: `0 0 ${W} ${P}`, role: "img", "aria-label": t("web.altitude"), class: "route-profile" });
  const line = heights.map((v, i) => `${(i / (heights.length - 1) * W).toFixed(1)} ${(P - 4 - (v - low) / (high - low) * (P - 10)).toFixed(1)}`).join("L");
  svg(profile, "path", { d: `M0 ${P}L${line}L${W} ${P}Z`, class: "route-area" });
  svg(profile, "path", { d: `M${line}`, class: "line" });
}
const routeFacts = r => [`${number(r.length / 1000, 2)} km`, r.climb && `↗ ${number(r.climb)} m`].filter(Boolean).join(" · ");

async function showRoutes(view) {
  const mine = request;
  const found = await api(`${base()}/routes`);
  if (mine !== request) return;
  if (!found.supported) return empty(view, found.live || found.date ? "web.routes_none" : "web.empty");
  if (!found.live && found.date) add(view, "p", { className: "muted small", textContent: t("web.routes_offline", { date: fullDay(found.date) }) });
  const adding = add(view, "section", { className: "card" });
  add(adding, "h3", { textContent: t("web.routes_add") });
  routeDrop(adding, found.live);
  const grid = add(view, "div", { className: "route-grid" });
  if (!found.items.length) add(grid, "p", { className: "muted", textContent: t("web.routes_empty") });
  for (const r of found.items) {
    const card = add(grid, "section", { className: "card route" });
    add(card, "h3", { textContent: r.name });
    add(card, "p", { className: "muted small", textContent: routeFacts(r) });
    routeMap(card, r);
    const actions = add(card, "div", { className: "row" });
    add(actions, "a", { className: "button", href: `/export/${encodeURIComponent(serial)}/route-${r.number}.gpx?lang=${lang}`, textContent: "GPX", download: "" });
    if (!found.live) continue;
    const remove = add(actions, "button", { textContent: t("web.routes_remove") });
    remove.onclick = async () => {
      if (!confirm(t("web.routes_confirm", { name: r.name }))) return;
      remove.disabled = true;
      try {
        const done = await api(`${base()}/routes/${r.number}/remove`, { route_id: r.route_id });
        await select("routes");
        say(t("web.routes_removed", done));
      } catch (e) {
        say(e.message, true);
        remove.disabled = false;
      }
    };
  }
}
/** Choose or drop a GPX file, look at it, then send it. Nothing reaches the watch before the last button. */
function routeDrop(card, live) {
  const zone = add(card, "label", { className: "drop" });
  icon(zone, "M12 16V5M7.5 9.5 12 5l4.5 4.5M5 16v3h14v-3");
  add(zone, "span", { textContent: t("web.routes_drop") });
  const file = add(zone, "input", { type: "file", accept: ".gpx,application/gpx+xml" });
  add(zone, "span", { className: "button", textContent: t("web.routes_choose") });
  const seen = add(card, "div");
  const preview = async chosen => {
    file.value = "";
    if (!chosen) return;
    if (!/\.gpx$/i.test(chosen.name)) return say(t("web.routes_not_gpx"), true);
    say();
    try {
      const gpx = await chosen.text();
      const route = await api(`${base()}/routes/preview`, { gpx, name: null });
      if (!card.isConnected) return;
      zone.hidden = true;
      showPreview(route, gpx, chosen.name.replace(/\.gpx$/i, ""));
    } catch (e) { say(e.message, true); }
  };
  const showPreview = (route, gpx, fallback) => {
    seen.replaceChildren();
    const split = add(seen, "div", { className: "route-preview" }), left = add(split, "div"), right = add(split, "div");
    routeMap(left, route);
    const label = add(right, "label", { className: "route-name" }, t("web.routes_name"));
    const name = add(label, "input", { type: "text", maxLength: 45, value: route.name || fallback });
    add(right, "p", { textContent: routeFacts(route) });
    if (route.original > route.count) add(right, "p", { className: "muted small", textContent: t("web.routes_reduced", { original: number(route.original), count: number(route.count) }) });
    add(right, "p", { className: "muted small", textContent: t("web.routes_warning") });
    if (!live) add(right, "p", { className: "small", textContent: t("web.routes_plug") });
    const actions = add(right, "div", { className: "row" });
    const send = add(actions, "button", { className: "primary", textContent: t("web.routes_send"), disabled: !live });
    add(actions, "button", { textContent: t("web.settings_undo"), onclick: () => { seen.replaceChildren(); zone.hidden = false; } });
    send.onclick = async () => {
      send.disabled = name.disabled = true;
      send.textContent = t("web.routes_sending");
      try {
        const stored = await api(`${base()}/routes`, { gpx, name: name.value.trim() || fallback });
        await select("routes");
        say(t("web.routes_sent", { name: stored.name }));
      } catch (e) {
        say(e.message, true);
        send.disabled = name.disabled = false;
        send.textContent = t("web.routes_send");
      }
    };
  };
  file.onchange = () => preview(file.files[0]);
  card.ondragover = e => { e.preventDefault(); zone.classList.add("over"); };
  card.ondragleave = e => { if (!card.contains(e.relatedTarget)) zone.classList.remove("over"); };
  card.ondrop = e => { e.preventDefault(); zone.classList.remove("over"); preview(e.dataTransfer.files[0]); };
}

// -- report ----------------------------------------------------------------

let reportPeriod = "week", reportStart = null;

// The first day of the week (Monday) or month of a date, and that period one step earlier or later.
function periodStart(isoDate, period) {
  const d = utc(isoDate);
  if (period === "week") d.setUTCDate(d.getUTCDate() - (d.getUTCDay() + 6) % 7);
  else d.setUTCDate(1);
  return iso(d);
}
function shiftPeriod(isoDate, period, dir) {
  const d = utc(isoDate);
  if (period === "week") d.setUTCDate(d.getUTCDate() + 7 * dir);
  else d.setUTCMonth(d.getUTCMonth() + dir);
  return iso(d);
}

function recordLabel(r) {
  const sport = r.sport ? ` (${r.sport})` : "";
  if (r.kind === "steps") return [t("web.most_steps"), v => number(v)];
  if (r.kind === "sleep") return [t("web.longest_night"), v => hours(v)];
  if (r.kind === "distance") return [t("web.longest_distance") + sport, v => `${number(v / 1000, 2)} km`];
  if (r.kind === "duration") return [t("web.longest_duration") + sport, v => clock(v)];
  if (r.kind === "ascent") return [t("web.highest_ascent") + sport, v => `${number(v)} m`];
  return [t("web.fastest", { distance: `${number(r.meters / 1000, r.meters % 1000 ? 1 : 0)} km` }) + sport, v => clock(v)];
}

// A signed difference: "+16 min", "-2 bpm", "0 min". A bedtime says earlier or later instead.
const signed = (v, unit = "") => {
  const r = Math.round(v), text = r > 0 ? `+${r}` : `${r}`;
  return unit ? `${text} ${unit}` : text;
};
const signedKm = d => (d > 0 ? `+${number(d / 1000, 2)} km` : `${number(d / 1000, 2)} km`);
const bedtimeDiff = d => {
  const r = Math.round(d);
  if (r === 0) return "0 min";
  return `${Math.abs(r)} min ${t(r > 0 ? "web.report.later" : "web.report.earlier")}`;
};

async function showReport(view) {
  if (!serial) return empty(view, "web.empty");
  const mine = request;
  const query = new URLSearchParams({ period: reportPeriod });
  if (reportStart) query.set("start", reportStart);
  let found;
  try { found = await api(`${base()}/report?${query}`); } catch (e) { return say(e.message, true); }
  if (mine !== request) return;
  reportStart = found.start;

  const row = add(view, "div", { className: "row filter no-print" });
  const list = add(add(row, "label", {}, t("web.period") + " "), "select", { "aria-label": t("web.period") });
  for (const [value, key] of [["week", "web.report.week"], ["month", "web.report.month"]])
    add(list, "option", { value, textContent: t(key) });
  list.value = reportPeriod;
  list.onchange = () => { reportPeriod = list.value; reportStart = null; select("report"); };
  const today = iso(new Date()), thisPeriod = periodStart(today, reportPeriod), nextStart = shiftPeriod(found.start, reportPeriod, 1);
  const previous = add(row, "button", {
    textContent: "←",
    disabled: !found.data_start || found.start <= found.data_start,
    onclick: () => { reportStart = shiftPeriod(found.start, reportPeriod, -1); select("report"); },
  });
  previous.setAttribute("aria-label", t("web.report.previous"));
  previous.title = t("web.report.previous");
  const following = add(row, "button", {
    textContent: "→",
    disabled: (!found.data_end || nextStart > found.data_end) && nextStart > thisPeriod,
    onclick: () => { reportStart = nextStart; select("report"); },
  });
  following.setAttribute("aria-label", t("web.report.next"));
  following.title = t("web.report.next");
  add(row, "button", { textContent: t("web.report.print"), onclick: () => window.print() });

  const title = reportPeriod === "week"
    ? `${t("web.report.week")} ${day(found.start)} – ${fullDay(found.end)}`
    : utc(found.start).toLocaleDateString(lang, { month: "long", year: "numeric", timeZone: "UTC" });
  add(view, "h2", { textContent: title });
  if (found.partial && found.previous_days)
    add(view, "p", { className: "notice", textContent: t("web.report.partial", { n: found.previous_days }) });

  // The value, the previous one and the difference of one figure, as a tile note.
  // The difference arrives computed from the values rounded as they are displayed.
  const note = (m, fmt, dfmt, count) => {
    const parts = [];
    if (m.previous != null) parts.push(t("web.report.before", { value: fmt(m.previous) }));
    if (m.difference != null) parts.push(dfmt(m.difference));
    else if (m.value != null && m.previous != null) parts.push(t("web.report.few"));
    if (count != null) parts.push(t("web.report.days", { n: count, of: found.days }));
    return parts.join(" · ");
  };

  const shown = [
    ["sleep", "web.sleep_average", v => hours(Math.round(v)), d => signed(d, "min")],
    ["bedtime", "web.report.bedtime", v => hhmm(Math.round(v)), bedtimeDiff],
    ["night_hr", "web.night_hr", v => `${number(v)} bpm`, d => signed(d, "bpm")],
    ["night_hrv", "web.hrv", v => `${number(v)} ms`, d => signed(d, "ms")],
    ["steps", "web.steps_average", v => number(Math.round(v)), d => signed(d)],
    ["active", "web.active_average", v => number(Math.round(v)), d => signed(d, "min")],
  ].filter(([name]) => found.metrics[name]?.value != null);
  if (shown.length) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: t("web.report.figures") });
    const tiles = add(card, "dl", { className: "tiles" });
    for (const [name, label, fmt, dfmt] of shown) {
      const m = found.metrics[name];
      tile(tiles, bare(t(label)), fmt(m.value), note(m, fmt, dfmt, m.count));
    }
  }

  // The days of the period next to the same days of the previous one: this period as
  // bars, the previous one as a short mark over each bar. Sleep is drawn in hours.
  const byDate = new Map(history.days.map(d => [d.date, d]));
  const chart = (title, value, show) => {
    const first = utc(found.start), before = utc(found.previous_start);
    const count = Math.round((utc(found.end) - first) / 864e5) + 1;
    const days = [];
    for (let i = 0; i < count; i++) {
      const cur = iso(new Date(+first + i * 864e5)), prev = iso(new Date(+before + i * 864e5));
      const now = byDate.get(cur), old = prev < found.start ? byDate.get(prev) : null;
      days.push({ date: cur, items: [now, old].filter(Boolean), cur: now, prev: old });
    }
    const known = d => d && value(d) != null;
    if (!days.some(s => known(s.cur) || known(s.prev))) return;
    const series = [
      { name: t("web.report.previous"), fill: "before", shape: "mark", value: s => (known(s.prev) ? value(s.prev) : 0), show: s => (known(s.prev) ? show(value(s.prev)) : "–") },
      { name: t("web.report.current"), fill: "f1", value: s => (known(s.cur) ? value(s.cur) : 0), show: s => (known(s.cur) ? show(value(s.cur)) : "–") },
    ];
    const saved = range;
    range = "days"; // daily bars, whatever period the other tabs show
    try { bars(view, title, days, series, 150, true); } finally { range = saved; }
  };
  chart(t("web.steps"), d => d.steps, v => number(v));
  chart(t("web.sleep"), d => (d.sleep_minutes == null ? null : d.sleep_minutes / 60), v => hours(Math.round(v * 60)));

  const sports = Object.entries(found.training);
  if (sports.length) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: t("web.report.training") });
    for (const [sport, e] of sports) {
      add(card, "h4", { textContent: sport });
      const tiles = add(card, "dl", { className: "tiles" });
      // Totals are exact counts: the difference is always shown, and 0 rather than "–".
      tile(tiles, t("web.sessions"), number(e.count.value), note(e.count, v => number(v), d => signed(d), null));
      tile(tiles, t("web.duration"), clock(e.duration.value), note(e.duration, v => clock(v), d => signed(d / 60, "min"), null));
      tile(tiles, t("web.distance"), `${number(e.distance.value / 1000, 2)} km`,
        note(e.distance, v => `${number(v / 1000, 2)} km`, signedKm, null));
      add(card, "p", { className: "muted small", textContent: t("web.report.days", { n: e.days, of: found.days }) });
    }
  }

  if (found.records.length) {
    const card = add(view, "section", { className: "card" });
    add(card, "h3", { textContent: t("web.report.records") });
    const tiles = add(card, "dl", { className: "tiles" });
    for (const r of found.records) {
      const [label, fmt] = recordLabel(r);
      tile(tiles, label, fmt(r.value), `${fullDay(r.date)} · ${t("web.report.before", { value: fmt(r.previous) })}`);
    }
  }

  if (!shown.length && !sports.length && !found.records.length)
    add(view, "p", { className: "muted", textContent: t("web.report.no_data") });
}

// Questions that need no model: each one is a calculation of answers.py.
const READY = [
  ["web.ask.example_overview", "overview", "judge", "last_7_days"],
  ["web.ask.example_sleep", "sleep", "judge", "last_7_days"],
  ["web.ask.example_weekday", "steps", "by_weekday", "everything"],
  ["web.ask.example_after_sport", "sleep", "after_sport", "everything"],
];
/** More of them, under an answer that has no figure. */
const MORE = [
  ["web.ask.example_activity", "steps", "compare_with_before", "last_28_days"],
  ["web.ask.example_heart", "night_hr", "compare_with_before", "last_7_days"],
  ["web.ask.example_sessions", "session_time", "highest", "everything"],
  ["web.ask.example_record", "steps", "highest", "everything"],
];
const SPORT_METRICS = ["sessions", "session_time", "session_distance", "session_hr"];
const TURNS = 6; // questions kept on the page, the newest first

/** The assistant of the home page. Its model is chosen in the settings. */
async function showAssistant(view) {
  const card = add(view, "section", { className: "card ask", "aria-label": t("web.ask") });
  const mine = request;
  let found;
  try { found = await api(`${base()}/ask`); } catch (e) { card.remove(); return say(e.message, true); }
  if (mine !== request) return;
  let ticket = 0; // a late answer must never replace a newer one

  const form = add(card, "div", { className: "ask-bar" });
  icon(form, "M12 2l2.1 6.4a2.4 2.4 0 0 0 1.5 1.5L22 12l-6.4 2.1a2.4 2.4 0 0 0-1.5 1.5L12 22l-2.1-6.4a2.4 2.4 0 0 0-1.5-1.5L2 12l6.4-2.1a2.4 2.4 0 0 0 1.5-1.5z", "ask-spark");
  const question = add(form, "input", {
    type: "text", className: "ask-question", maxLength: 2000, disabled: !!found.error, "aria-label": t("web.ask.question_label"),
    placeholder: t(found.error ? "web.ask.no_model" : "web.ask.question_placeholder"),
  });
  const button = add(form, "button", { className: "primary ask-send", title: t("web.ask.send"), "aria-label": t("web.ask.send"), hidden: !!found.error });
  icon(button, "M12 19V5M5.5 11.5 12 5l6.5 6.5");
  const examples = add(card, "div", { className: "row ask-examples" });
  const out = add(card, "div", { className: "ask-out", "aria-live": "polite" });

  let before = null; // the last question with its calculations, so that "and in May?" is understood

  const show = (turn, result) => {
    const block = add(turn, "div", { className: "ask-result" });
    add(block, "h3", { textContent: result.understood });
    const list = add(block, "ul", { className: "advice" });
    for (const item of result.items) {
      const li = add(list, "li", { className: item.level });
      if (item.level !== "info") add(li, "strong", { textContent: t(`web.level.${item.level}`) });
      const text = add(li, "p", { textContent: item.text + " " });
      if (item.source) add(text, "a", { href: item.source, target: "_blank", rel: "noreferrer", textContent: t("web.source") });
    }
  };
  const choiceOf = ({ metric, measure, period, sport }) => ({ metric, measure, period, sport: sport ?? null });
  const remember = (asked, results) => { before = { question: asked || results[0].understood, calculations: results.map(choiceOf) }; };
  /** What can be asked next about the same metric; after an overview, the metrics it holds. */
  const suggest = (turn, { metric, measure, period, sport }) => {
    turn.parentNode.querySelectorAll(".ask-next").forEach(old => old.remove()); // only under the last answer
    const row = add(turn, "div", { className: "row ask-examples ask-next" });
    const { metrics, measures } = found.labels;
    const next = metric === "overview" ? ["sleep", "night_hrv", "steps"].map(m => [metrics[m], m, "judge", "last_7_days", null])
      : ["compare_with_before", "by_weekday", "after_sport", "highest", "list"]
        .filter(m => m !== measure && found.supported[metric].includes(m)).slice(0, 3).map(m => [measures[m], metric, m, period, sport]);
    for (const [name, ...choice] of next) {
      const text = name[0].toUpperCase() + name.slice(1);
      add(row, "button", { textContent: text, onclick: () => calculate(text, ...choice) });
    }
  };
  const stillMine = (mineTicket, askedSerial) => mine === request && mineTicket === ticket && serial === askedSerial;
  /** Show the question at once above the older ones, then what `get` brings. The menus replace their own last answer. */
  const answer = async (asked, get) => {
    const mineTicket = ++ticket, askedSerial = serial;
    out.querySelectorAll(".ask-wait").forEach(old => old.closest(".ask-turn").remove()); // no longer waited for
    if (!asked && out.firstChild?.dataset.menus) out.firstChild.remove();
    const turn = add(null, "div", { className: "ask-turn" });
    if (!asked) turn.dataset.menus = "yes";
    out.prepend(turn);
    while (out.children.length > TURNS) out.lastChild.remove();
    if (asked) add(turn, "p", { className: "ask-asked", textContent: asked });
    const wait = add(turn, "div", { className: "ask-wait", role: "status", "aria-label": t("web.ask.thinking") }, add(null, "i"), add(null, "i"), add(null, "i"));
    try {
      const result = await get();
      if (stillMine(mineTicket, askedSerial)) { wait.remove(); return { turn, result }; }
    } catch (e) {
      if (stillMine(mineTicket, askedSerial)) { turn.remove(); say(e.message, true); }
    }
  };
  const calculate = async (asked, metric, measure, period, sport) => {
    const got = await answer(asked, () => api(`${base()}/answer`, { metric, measure, period, ...(sport ? { sport } : {}) }));
    if (!got) return;
    show(got.turn, got.result);
    suggest(got.turn, got.result);
    remember(asked, [got.result]);
  };
  const ready = (row, questions) => {
    for (const [key, ...choice] of questions) add(row, "button", { textContent: t(key), onclick: () => calculate(t(key), ...choice) });
  };
  ready(examples, READY);

  // The menus always work, with or without a model, and answer at once when changed.
  const menus = add(null, "div", { className: "row ask-menus", hidden: true });
  const own = add(examples, "button", { textContent: t("web.ask.menus"), "aria-expanded": "false", onclick: () => {
    menus.hidden = !menus.hidden;
    own.setAttribute("aria-expanded", !menus.hidden);
    if (!menus.hidden) answerMenus();
  } });
  examples.after(menus);
  const menu = key => add(add(menus, "label", {}, t(key) + " "), "select", { className: "ask-choice" });
  const metricList = menu("web.ask.metric"), measureList = menu("web.ask.measure"), periodList = menu("web.period"), sportList = menu("web.ask.sport");
  for (const [id, text] of Object.entries(found.labels.metrics)) add(metricList, "option", { value: id, textContent: text });
  for (const period of found.periods) add(periodList, "option", { value: period.id, textContent: period.label });
  for (const sport of ["", ...found.sports]) add(sportList, "option", { value: sport, textContent: sport || t("web.ask.any_sport") });
  periodList.value = "last_7_days";
  const fillMeasures = metric => {
    // The measures menu only shows what the metric supports.
    const chosen = measureList.value;
    measureList.replaceChildren(...found.supported[metric].map(measure =>
      add(null, "option", { value: measure, textContent: found.labels.measures[measure] })));
    if (found.supported[metric].includes(chosen)) measureList.value = chosen;
    fillSports();
  };
  /** Only the sessions have a sport, and the nights after one. */
  const fillSports = () => {
    sportList.parentNode.hidden = !(SPORT_METRICS.includes(metricList.value) || measureList.value === "after_sport") || !found.sports.length;
    if (sportList.parentNode.hidden) sportList.value = "";
  };
  const answerMenus = () => calculate("", metricList.value, measureList.value, periodList.value, sportList.value);
  metricList.onchange = () => { fillMeasures(metricList.value); answerMenus(); };
  measureList.onchange = () => { fillSports(); answerMenus(); };
  periodList.onchange = sportList.onchange = answerMenus;
  fillMeasures(metricList.value);

  const send = async () => {
    const asked = question.value.trim();
    if (!asked || button.disabled) return;
    button.disabled = true;
    question.value = "";
    try {
      const got = await answer(asked, () => api(`${base()}/ask`, { question: asked, model: chosenModel(found.models), before }));
      if (!got) return;
      const { turn, result } = got;
      if (result.calculations.length) {
        result.calculations.forEach(one => show(turn, one));
        // The menus take the first calculation: a misread question is corrected with one click.
        const first = result.calculations[0];
        metricList.value = first.metric;
        fillMeasures(first.metric);
        measureList.value = first.measure;
        fillSports();
        periodList.value = first.period;
        sportList.value = first.sport ?? "";
        suggest(turn, first);
        remember(asked, result.calculations);
      } else {
        turn.parentNode.querySelectorAll(".ask-next").forEach(old => old.remove());
        add(turn, "p", { className: "ask-result", textContent: t(result.help ? "web.ask.help" : "web.ask.not_measured") });
        ready(add(turn, "div", { className: "row ask-examples ask-next" }), MORE);
      }
      const details = add(turn, "details", { className: "ask-received small" });
      add(details, "summary", { textContent: t("web.ask.received") });
      add(details, "p", { className: "muted small", textContent: t("web.ask.model_used", { model: result.model }) });
      add(details, "pre", { className: "ask-facts", textContent: result.sent });
    } finally {
      button.disabled = false;
      question.focus();
    }
  };
  button.onclick = send;
  question.onkeydown = e => { if (e.key === "Enter" && !e.isComposing) send(); };
}

/** The model chosen in the settings when it is still installed, else the largest one. */
function chosenModel(models) {
  const kept = localStorage.getItem("model");
  return models.find(m => m.name === kept)?.name ?? models.reduce((a, b) => a.size >= b.size ? a : b).name;
}

/** Where the data is: an update of the app never touches this folder. */
async function showStorage(view) {
  const card = add(view, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.storage") });
  add(card, "p", { className: "muted", textContent: t("web.storage_note") });
  if (!serial) return;
  const mine = request;
  let found;
  try { found = await api(`${base()}/storage`); } catch (e) { return say(e.message, true); }
  if (mine !== request) return;
  add(card, "p", { className: "path", textContent: found.real ? `${found.directory} → ${found.real}` : found.directory });
  const tiles = add(card, "dl", { className: "tiles" });
  tile(tiles, t("web.storage_days"), number(found.days), found.first ? t("web.report.range", { first: fullDay(found.first), last: fullDay(found.last) }) : "");
  tile(tiles, t("web.storage_nights"), number(found.nights));
  tile(tiles, t("web.sessions"), number(found.sessions));
  tile(tiles, t("web.storage_size"), t("web.storage_megabytes", { value: number(found.bytes / 1e6, 1) }), t("web.storage_files", { n: found.files }));
}

function showBackup(view) {
  const card = add(view, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.backups") });
  add(card, "p", { className: "muted", textContent: t("web.backups_note") });
  const row = add(card, "div", { className: "row actions" });
  const file = add(null, "input", { type: "file", accept: ".zip,.age", hidden: true });
  const run = (key, action) => {
    const button = add(row, "button", { textContent: t(key) });
    return async () => {
      button.disabled = true;
      button.textContent = t("web.preparing");
      try { await action(); } catch (e) { say(e.message, true); }
      button.disabled = false;
      button.textContent = t(key);
    };
  };
  const save = run("web.download_backup", async () => {
    const r = await fetch(`/backup.zip?lang=${lang}`);
    if (!r.ok) throw new Error((await r.json()).error);
    const name = r.headers.get("Content-Disposition").match(/"(.+)"/)[1], url = URL.createObjectURL(await r.blob());
    add(null, "a", { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    say(t("web.backup_ready"));
  });
  row.firstChild.onclick = save;
  const bring = run("web.import_backup", async () => {
    const r = await fetch("/api/restore", { method: "POST", headers: { "Accept-Language": lang, "Content-Type": "application/zip" }, body: file.files[0] });
    const result = await r.json();
    file.value = "";
    if (!r.ok) throw new Error(result.error);
    await refresh();
    history = serial ? await api(`${base()}/history`) : EMPTY;
    say(t("web.imported", { n: result.added, unchanged: result.unchanged, kept: result.kept }));
  });
  row.lastChild.onclick = () => file.click();
  file.onchange = () => file.files.length && bring();
  row.append(file);
}

async function showStartDate(page) {
  const mine = request;
  let found;
  try { found = await api(`${base()}/start-date`); } catch (e) { return say(e.message, true); }
  if (mine !== request) return;
  const card = add(page, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.start_date") });
  add(card, "p", { className: "muted", textContent: t("web.start_date_note") });
  const row = add(card, "div", { className: "row actions" });
  const label = add(row, "label", {}, `${t("web.date")} `);
  const field = add(label, "input", { type: "date", value: found.start ?? "" });
  const save = add(row, "button", { textContent: t("web.save") });
  const clear = add(row, "button", { textContent: t("web.start_clear") });
  const send = async (start, key) => {
    save.disabled = clear.disabled = true;
    try {
      await api(`${base()}/start-date`, { start });
      field.value = start ?? "";
      history = await api(`${base()}/history`);
      say(t(key, { day: start ?? "" }));
    } catch (e) { say(e.message, true); }
    save.disabled = clear.disabled = false;
  };
  save.onclick = () => send(field.value, "web.start_saved");
  clear.onclick = () => send(null, "web.start_cleared");
}

/** One line of settings: its name at the left, its control at the right. */
function field(parent, name, control) {
  const row = add(parent, "div", { className: "field" });
  const label = add(row, control.matches("input, select") ? "label" : "span", { textContent: name });
  if (label.htmlFor !== undefined) label.htmlFor = control.id = `field-${++field.count}`;
  row.append(control);
  return row;
}
field.count = 0;

/** A choice among a few: a switch for on and off, buttons side by side for short names, else a list. */
function choiceControl(name, choices, value, change, disabled = false) {
  const ids = Object.keys(choices);
  if (ids.length === 2 && ids.includes("on") && ids.includes("off")) {
    const input = add(null, "input", { type: "checkbox", role: "switch", className: "switch", checked: value === "on", disabled });
    input.onchange = () => change(input.checked ? "on" : "off");
    return input;
  }
  if (ids.length <= 3 && Object.values(choices).join("").length <= (ids.length === 2 ? 34 : 26)) {
    const box = add(null, "span", { className: "segments", role: "radiogroup", "aria-label": name }), group = `choice-${++field.count}`;
    for (const id of ids) {
      const label = add(box, "label");
      add(label, "input", { type: "radio", name: group, checked: id === value, disabled, onchange: () => change(id) });
      label.append(choices[id]);
    }
    return box;
  }
  const list = add(null, "select", { disabled, onchange: () => change(list.value) });
  for (const id of ids) add(list, "option", { value: id, textContent: choices[id] });
  list.value = value;
  return list;
}

/** What belongs to this app and not to the watch: it is there without a watch too. */
function showApp(section) {
  const card = add(section, "section", { className: "card" });
  const fields = add(card, "div", { className: "fields" });
  const choice = (key, values, value, change) => field(fields, t(key), choiceControl(t(key), values, value, change));
  choice("web.language", about.languages, lang, value => {
    localStorage.setItem("language", value);
    sessionStorage.setItem("tab", "settings"); // come back here
    sessionStorage.setItem("settings", "web.app");
    location.reload();
  });
  choice("web.background", { on: "", off: "" }, movingSky() ? "on" : "off", value => {
    localStorage.setItem("background", value);
    sky.animate(movingSky());
  });
  if (!about.bluetooth) return;
  const routes = { auto: t("web.route.auto"), usb: t("web.route.usb") };
  choice("web.route", routes, cableOnly() ? "usb" : "auto", value => {
    localStorage.setItem("route", value);
    refresh();
  });
  const paired = devices.some(d => d.bluetooth);
  add(card, "p", { className: "muted small", textContent: t(paired ? "web.bluetooth_note" : "web.bluetooth_pair") });
}

async function showAssistantSettings(section) {
  const card = add(section, "section", { className: "card" });
  const fields = add(card, "div", { className: "fields" });
  field(fields, t("web.ask.on_home"), choiceControl("", { on: "", off: "" }, localStorage.getItem("assistant") ?? "on",
    value => localStorage.setItem("assistant", value)));
  if (serial) {
    const mine = request;
    let found;
    try { found = await api(`${base()}/ask`); } catch (e) { return say(e.message, true); }
    if (mine !== request) return;
    if (found.error) add(card, "p", { className: "notice", textContent: found.error });
    else field(fields, t("web.ask.model"), choiceControl(t("web.ask.model"), Object.fromEntries(found.models.map(m => [m.name, m.name])),
      chosenModel(found.models), value => localStorage.setItem("model", value)));
  }
  add(card, "p", { className: "muted small", textContent: t("web.ask.local_note") });
}

/**
 * The settings of the watch. Without the cable they are shown as last copied and cannot be changed:
 * what can be set is visible all the same, with what to do.
 */
async function showWatchSettings(section) {
  const mine = request, asked = serial;
  const view = add(null, "div"), wait = add(null, "div", { className: "waiting", role: "status", "aria-label": t("web.loading") });
  section.lastElementChild.replaceWith(view);
  if (!serial) return empty(view, "web.empty");
  view.append(wait);
  live = !!device()?.connected && !busy;
  let found = { live: false, date: null, items: [] };
  try { found = await api(`${base()}/settings`); } catch (e) { if (live) say(e.message, true); }
  if (mine !== request || serial !== asked || !view.isConnected) return;
  wait.remove();
  live = found.live;
  const locked = !found.live;

  const head = add(view, "section", { className: `card link-state${locked ? "" : " on"}` });
  const drawing = svg(head, "svg", { viewBox: "0 0 84 48", "aria-hidden": "true" });
  const plug = svg(drawing, "g", { class: "plug" });
  svg(plug, "path", { d: "M2 24h14M16 16h16v16H16zM32 20h7v8h-7" });
  svg(drawing, "path", { d: "M46 15v18M58 11h14a6 6 0 0 1 6 6v14a6 6 0 0 1-6 6H58a6 6 0 0 1-6-6V17a6 6 0 0 1 6-6zM60 11l2-8h6l2 8M60 37l2 8h6l2-8" });
  const words = add(head, "div");
  add(words, "h3", { textContent: t(!locked ? "web.settings_live" : busy ? "web.settings_busy" : "web.settings_offline") });
  const d = device();
  add(words, "p", { className: "muted", textContent: locked
    ? (found.date ? t("web.settings_copy", { date: `${fullDay(found.date)}, ${time(found.date)}` }) : "")
    : [d?.clock && t("web.clock", { time: `${fullDay(d.clock)}, ${time(d.clock)}` }), t("web.backup")].filter(Boolean).join(" · ") });
  const profile = document.querySelector('.settings-list [data-page="web.settings_profile"]');
  profile.hidden = !found.items.some(s => groupPage(s.group) === profile.dataset.page);
  if (profile.hidden && settingsPage === profile.dataset.page) document.querySelector(".settings-list button").click();
  if (!found.items.length) return empty(view, "web.no_settings");

  const changes = {}, invalid = new Set();
  const groups = add(view, "div", { className: `groups${locked ? " locked" : ""}` });
  const bar = add(view, "div", { className: "save-bar", hidden: true });
  const count = add(bar, "span");
  add(bar, "button", { textContent: t("web.settings_undo"), onclick: () => showWatchSettings(section) });
  const save = add(bar, "button", { className: "primary", textContent: t("web.save") });
  const update = () => {
    const n = Object.keys(changes).length;
    pendingChanges = n > 0;
    bar.hidden = !n;
    // Seen from the other pages too.
    for (const b of document.querySelectorAll(".settings-list button")) {
      b.classList.toggle("unsaved", found.items.some(s => s.key in changes && groupPage(s.group) === b.dataset.page));
    }
    count.textContent = t("web.settings_changes", { n });
    save.disabled = invalid.size > 0;
  };
  update();
  for (const [group, present] of Map.groupBy(found.items, s => s.group)) {
    const card = add(groups, "section", { className: "card", "data-page": groupPage(group) });
    add(card, "h3", { textContent: t(`group.${group}`) });
    const fields = add(card, "div", { className: "fields" });
    for (const s of present) {
      const { key } = s, name = t(`setting.${key}`);
      let row, control;
      const change = (value, valid = true) => {
        value === s.value ? delete changes[key] : changes[key] = value;
        valid ? invalid.delete(key) : invalid.add(key);
        row.classList.toggle("changed", key in changes);
        update();
      };
      if (s.type === "choice") {
        // A value this app does not know stays selected and is never sent back.
        const known = s.choices.includes(s.value) ? s.choices : [s.value, ...s.choices];
        control = choiceControl(name, Object.fromEntries(known.map(c => [c, texts[`value.${c}`] ?? c])), s.value, change, locked);
        row = field(fields, name, control);
        continue;
      }
      const input = s.type === "time" ? add(null, "input", { type: "time", required: true, disabled: locked })
        : add(null, "input", { type: "number", min: s.min, max: s.max, step: s.step, required: true, disabled: locked });
      input.value = s.value;
      input.oninput = () => change(input.value, input.checkValidity());
      row = field(fields, name, input);
      if (s.unit) { input.remove(); add(row, "span", {}, input, add(null, "span", { className: "unit", textContent: ` ${s.unit}` })); }
    }
  }
  save.onclick = async () => {
    save.disabled = true;
    save.textContent = t("web.saving");
    try {
      const { changed } = await api(`${base()}/settings`, changes);
      pendingChanges = false;
      await showWatchSettings(section);
      say(t("web.saved", { n: changed.length }));
    } catch (e) {
      say(e.message, true);
      save.disabled = false;
      save.textContent = t("web.save");
    }
  };
}
let pendingChanges = false; // never throw away what the person is typing

const SETTINGS_PAGES = {
  "web.settings_watch": "M8 7l.7-4h6.6l.7 4M8 17l.7 4h6.6l.7-4M12 9.5V12l1.8 1.2M18 12a6 6 0 1 1-12 0 6 6 0 0 1 12 0z",
  "web.settings_profile": "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM4.5 20.5a7.5 7.5 0 0 1 15 0",
  "web.app": "M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0zM11 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z",
  "web.ask": "M12 3l2 6.5 7 2.5-7 2.5-2 6.5-2-6.5L3 12l7-2.5z",
  "web.your_data": "M20 6c0 1.7-3.6 3-8 3S4 7.7 4 6s3.6-3 8-3 8 1.3 8 3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
};
/** The settings of the watch are on two pages, which are saved together. */
const groupPage = group => ["format", "body"].includes(group) ? "web.settings_profile" : "web.settings_watch";
let settingsPage = sessionStorage.getItem("settings"); // kept when the page is drawn again, after a copy for example
sessionStorage.removeItem("settings");

/** One page at a time. All are built at once: a change not saved yet is still there on the way back. */
function showSettings(view) {
  const page = add(view, "div", { className: "settings" });
  const list = add(page, "nav", { className: "settings-list", "aria-label": t("web.settings") }), content = add(page, "div");
  const parts = {}, buttons = {};
  const turnTo = key => {
    settingsPage = key;
    for (const k in parts) {
      parts[k].hidden = parts[k] !== parts[key];
      k === key ? buttons[k].setAttribute("aria-current", "page") : buttons[k].removeAttribute("aria-current");
    }
    watch.dataset.page = key;
    watch.firstChild.textContent = t(watch.hidden ? "web.settings_watch" : key);
  };
  for (const key in SETTINGS_PAGES) {
    if (key === "web.settings_profile") parts[key] = parts["web.settings_watch"]; // the same page, with other cards
    else add(parts[key] = add(content, "section", { className: "settings-page" }), "h2", { textContent: t(key) });
    buttons[key] = add(list, "button", { "data-page": key, onclick: () => { turnTo(key); scrollTo(0, 0); } });
    icon(buttons[key], SETTINGS_PAGES[key]);
    buttons[key].append(t(key));
  }
  const watch = parts["web.settings_watch"];
  watch.id = "watch-settings";
  turnTo(settingsPage in parts ? settingsPage : "web.settings_watch");
  if (device()) {
    const { serial: own, name } = device();
    const input = add(null, "input", { type: "text", maxLength: 30, className: "wide", placeholder: name, value: localStorage.getItem(`name-${own}`) ?? "" });
    input.onchange = () => {
      const given = input.value.trim();
      given ? localStorage.setItem(`name-${own}`, given) : localStorage.removeItem(`name-${own}`);
      refresh();
    };
    field(add(watch, "section", { className: "card", "data-page": "web.settings_watch" }), t("web.device_name"), input);
  }
  add(watch, "div");
  showApp(parts["web.app"]);
  showAssistantSettings(parts["web.ask"]);
  const stored = parts["web.your_data"], kept = add(stored, "div"), start = add(stored, "div");
  showStorage(kept);
  showBackup(kept);
  if (serial) showStartDate(start);
  return showWatchSettings(watch);
}

async function open(show) {
  request++;
  live = null;
  pendingChanges = false;
  hideTip();
  say();
  $("view").replaceChildren();
  try { await show(); } catch (e) { say(e.message, true); }
}
const TABS = {
  overview: showOverview, sleep: showSleep, activity: showActivity, sessions: showSessions,
  routes: showRoutes, report: showReport, settings: showSettings,
};
function mark(tab) {
  current = tab;
  weightOpen = false; // a tab change leaves the weight view
  for (const b of $("tabs").children) b.setAttribute("aria-selected", b.dataset.tab === tab);
  $("sync").hidden = tab === "overview"; // the home page has a large one
  placeMark();
}
/** The pill behind the open tab slides to it. */
function placeMark() {
  const open = $("tabs").querySelector("[aria-selected=true]");
  if (!open) return;
  $("tabs").style.setProperty("--tab-x", `${open.offsetLeft}px`);
  $("tabs").style.setProperty("--tab-w", `${open.offsetWidth}px`);
  $("tabs").scrollLeft = open.offsetLeft - ($("tabs").clientWidth - open.offsetWidth) / 2; // on a phone they do not all fit
}
function select(tab) {
  mark(tab);
  return open(() => TABS[tab]($("view")));
}

const device = () => devices.find(d => d.serial === serial);
/** The name the person gave it, else its own, with the serial number only when two have the same. */
function deviceName(d) {
  const given = x => localStorage.getItem(`name-${x.serial}`) || x.name;
  return devices.some(x => x !== d && given(x) === given(d)) ? `${given(d)} (${d.serial})` : given(d);
}
const base = () => `/api/${encodeURIComponent(serial)}`;
const cableOnly = () => localStorage.getItem("route") === "usb";
/** The cable is faster, and the only way to set the clock: Bluetooth is for a watch that is not plugged in. */
const wireless = d => !!d?.bluetooth && !d.connected && !cableOnly();

async function refresh() {
  try {
    devices = (await api("/api/devices")).filter(d => d.connected || d.copied || wireless(d));
  } catch (e) {
    $("watch").textContent = e.message;
    return;
  }
  if (!device()) serial = (devices.find(d => d.connected) ?? devices.find(d => d.serial === localStorage.getItem("device")) ?? devices[0])?.serial ?? null;
  const list = $("device");
  list.hidden = devices.length < 2;
  list.replaceChildren(...devices.map(d => add(null, "option", { value: d.serial, textContent: deviceName(d) })));
  list.value = serial;
  showStatus();
  const d = device();
  if (d?.syncing && !busy) follow({ running: true, files: 0 }); // started before this page was loaded
  // The cable was plugged in or removed: the settings of the watch open or close by themselves.
  if (live != null && !busy && live !== !!d?.connected && !pendingChanges) showWatchSettings($("watch-settings"));
}
function showStatus() {
  const d = device();
  // A band has no routes: its copy tells. Before a first copy, the page itself says so.
  document.querySelector("#tabs [data-tab=routes]").hidden = !!d?.copied && !d.routes;
  $("watch").classList.toggle("on", !!d?.connected || wireless(d));
  $("watch").textContent = [
    devices.length < 2 && d && deviceName(d), t(d?.connected ? "web.by_cable" : wireless(d) ? "web.by_bluetooth" : "web.absent"),
    d?.connected && d.battery != null && `${d.battery} %`,
  ].filter(Boolean).join(" · ");
  showSync();
}
/** Draw the ring of a copy button. Its texts and its state are given by showSync(). */
function orb(button) {
  const root = svg(button, "svg", { viewBox: "0 0 200 200", "aria-hidden": "true" }), id = `ring-${++field.count}`;
  const colours = svg(svg(root, "defs"), "linearGradient", { id, x1: 0, y1: 0, x2: 1, y2: 1 });
  [1, 2, 3].forEach(n => svg(colours, "stop", { offset: (n - 1) / 2, class: `stop${n}` }));
  const ring = { cx: 100, cy: 100, r: 88, pathLength: 100, stroke: `url(#${id})`, transform: "rotate(-90 100 100)" };
  svg(root, "circle", { cx: 100, cy: 100, r: 88, class: "track" });
  svg(root, "circle", { ...ring, class: "charge", "stroke-dasharray": "100 100", "stroke-dashoffset": 100, visibility: "hidden" });
  svg(svg(root, "g", { class: "turning" }), "circle", { ...ring, "stroke-dasharray": "34 66" });
  svg(root, "path", { class: "arrows", d: "M80 57a20 20 0 0 1 35-10l5 5M120 38v14h-14M120 65a20 20 0 0 1-35 10l-5-5M80 84V70h14" });
  svg(root, "path", { class: "check", pathLength: 1, d: "M80 62l14 14 28-30" });
  const text = add(button, "span", { className: "orb-text" });
  add(text, "span", { className: "orb-main" });
  add(text, "span", { className: "orb-sub" });
}
const relative = new Intl.RelativeTimeFormat(lang, { numeric: "auto", style: "short" });
function since(iso) {
  const minutes = Math.round((Date.now() - new Date(iso)) / 60000);
  if (minutes < 1) return relative.format(0, "second");
  if (minutes < 60) return relative.format(-Math.max(0, minutes), "minute");
  return minutes < 1440 ? relative.format(-Math.round(minutes / 60), "hour") : relative.format(-Math.round(minutes / 1440), "day");
}
let copied = null; // the files of the copy that runs, or "done" for a few seconds after it
let share = null; // how much of that copy is done, from 0 to 1; null while the watch lists its files
function showSync() {
  const d = device(), near = wireless(d), can = !!d?.connected || near;
  $("device").disabled = busy;
  sky.energy(busy ? 1 : 0);
  const state = busy ? "busy" : copied === "done" ? "done" : can ? "" : "off";
  // The ring is the battery when it is known; during a copy, how far it is. Never quite empty then: it has begun.
  const level = busy ? (share == null ? 0 : Math.max(2, share * 100)) : state === "done" ? 100 : d?.connected ? d.battery ?? 0 : 0;
  const main = busy ? `${Math.floor((share ?? 0) * 100)} %` : t(state === "done" ? "web.sync_done" : "web.sync");
  const sub = busy ? (share == null ? t("web.sync_listing") : `${number(copied)} ${t("web.sync_files", { n: copied })}`) : d?.last_copy ? t("web.sync_last", { when: since(d.last_copy) }) : "";
  for (const button of document.querySelectorAll(".orb")) {
    button.disabled = busy || !can;
    for (const name of ["busy", "done", "off"]) button.classList.toggle(name, name === state);
    button.classList.toggle("listing", busy && share == null);
    const charge = button.querySelector(".charge");
    charge.setAttribute("stroke-dashoffset", 100 - level);
    charge.setAttribute("visibility", level ? "visible" : "hidden"); // an empty one would leave a dot
    button.querySelector(".orb-main").textContent = main;
    button.querySelector(".orb-sub").textContent = sub;
    button.title = busy ? t("web.syncing", { n: copied ?? 0 }) : t("web.sync");
    button.setAttribute("aria-label", button.title);
  }
  if ($("sync-hint")) $("sync-hint").textContent = busy ? (near ? t("web.syncing_bluetooth") : "")
    : d?.error ? d.error : d?.connected ? (d.battery != null ? t("web.battery", { percent: d.battery }) : "") : t(near ? "web.wireless" : "web.offline");
}
/** Show a copy that runs on the computer until it ends. A first copy over Bluetooth takes minutes. */
async function follow(state) {
  busy = true;
  copied = state.files;
  share = state.share ?? null;
  showSync();
  try {
    while (state.running) {
      copied = state.files;
      share = state.share ?? null;
      showSync();
      await new Promise(done => setTimeout(done, 500));
      state = await api(`${base()}/sync`);
    }
    busy = false;
    copied = state.error ? null : "done";
    if (copied) setTimeout(() => { if (copied === "done") { copied = null; showSync(); } }, 6000);
    await refresh(); // the time of the copy
    await reload(); // after a failure too: the files copied before it are kept
    if (state.error) throw new Error(state.error);
    const { drift, zone } = state;
    const fixed = drift == null ? t("web.clock_unknown") : zone ? t("web.zone_fixed")
      : Math.abs(drift) > 2 ? t("web.clock_fixed", { gap: gap(drift) }) : t("web.clock_right");
    say(t("web.synced", { n: state.copied }) + " " + fixed);
  } catch (e) { say(e.message, true); }
  busy = false;
  showSync();
  refresh();
}
async function reload() {
  history = serial ? await api(`${base()}/history`) : EMPTY;
  // After a weigh-in or a removal, stay on the view where it was done.
  if (weightOpen && current === "overview") return open(() => showWeight($("view")));
  // The device chosen has no routes: its tab is hidden.
  await select($("tabs").querySelector(`[data-tab=${current}]`).hidden ? "overview" : current);
}

async function startSync() {
  busy = true;
  copied = 0;
  share = null;
  showSync();
  let state;
  try {
    state = await api(`${base()}/sync`, { bluetooth: wireless(device()) });
  } catch (e) {
    busy = false;
    showSync();
    return say(e.message, true);
  }
  follow(state);
}
orb($("sync"));
$("sync").onclick = startSync;
$("device").setAttribute("aria-label", t("web.device"));
$("device").onchange = async () => {
  serial = $("device").value;
  localStorage.setItem("device", serial);
  showStatus();
  try { await reload(); } catch (e) { say(e.message, true); }
  refresh();
};
for (const tab in TABS) {
  const b = add($("tabs"), "button", { textContent: t(`web.${tab}`), onclick: () => select(tab) });
  b.dataset.tab = tab;
  b.setAttribute("role", "tab");
}
addEventListener("resize", placeMark);
$("version").textContent = `Nanuk Sync ${about.version}`;
if (sessionStorage.getItem("tab") in TABS) current = sessionStorage.getItem("tab");
sessionStorage.removeItem("tab");
$("view").textContent = t("web.loading");
await refresh();
try { await reload(); } catch (e) { say(e.message, true); }
setInterval(async () => {
  if (document.hidden || busy) return;
  const before = serial;
  await refresh();
  if (serial !== before && !busy) reload().catch(e => say(e.message, true));
}, 15000);
