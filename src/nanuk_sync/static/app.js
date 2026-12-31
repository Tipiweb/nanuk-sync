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
function say(text, bad = false) {
  const m = $("message");
  m.hidden = !text;
  m.textContent = text ?? "";
  m.classList.toggle("bad", bad);
  if (text) m.scrollIntoView({ block: "nearest" });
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
let devices = [], serial = null, history = EMPTY, current = "overview", request = 0, busy = false;
let weightOpen = false; // the weight view is open inside the Home tab
const HOME_TITLES = {
  night: "web.home_night", night_hr: "web.home_night_hr", night_hrv: "web.home_night_hrv", breathing: "web.breathing",
  balance: "web.balance", activity: "web.home_activity", weight: "web.home_weight",
  session: "web.home_session", week: "web.home_week",
};
const HOME_WIDGETS = Object.keys(HOME_TITLES);

function tile(parent, name, value, note) {
  const box = add(parent, "div");
  add(box, "dt", { textContent: name });
  add(box, "dd", { textContent: value });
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
  const title = add(card, "h3", { className: "widget-title" });
  add(title, "button", { className: "widget-link", textContent: t(HOME_TITLES[name]), onclick: onopen });
  add(card, "p", { className: "widget-value", textContent: value });
  const chart = hasChart ? add(card, "div", { className: "widget-chart" }) : null;
  if (note) add(card, "p", { className: "widget-note muted", textContent: note });
  return { card, chart };
}

// The width of a drawing on screen: its box has no padding, unlike a card.
const widgetWidth = box => Math.max(120, box.clientWidth);

// The phases of the last night as thin blocks on 4 levels, or one bar with
// interruptions when the device does not know the stages.
function nightWidgetSvg(box, night, label) {
  const W = widgetWidth(box), H = 56;
  const lanes = night.stages === false
    ? [["asleep", "f1"], ["awake", "f0"]]
    : [["awake", "f0"], ["rem", "f3"], ["light", "f2"], ["deep", "f1"]];
  const row = H / lanes.length;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  const x = s => s / night.seconds * W;
  night.phases.forEach((p, i) => {
    const end = night.phases[i + 1]?.at ?? night.seconds;
    const lane = lanes.findIndex(([stage]) => stage === p.stage);
    if (end <= p.at || lane < 0) return;
    svg(root, "rect", {
      x: x(p.at).toFixed(1), y: (row * lane + 2).toFixed(1),
      width: Math.max(1, x(end) - x(p.at) - 0.5).toFixed(1), height: (row - 4).toFixed(1),
      rx: 1, class: lanes[lane][1],
    });
  });
}

// A line over 14 days, the band that holds 8 of 10 past nights behind it,
// a dot on the last value, and a break where a day is missing.
function metricWidgetSvg(box, metric, label) {
  const W = widgetWidth(box), H = 56, pad = 4;
  const values = metric.series.map(s => s.value);
  const known = values.filter(v => v != null);
  if (!known.length) return;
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
  svg(root, "path", { d, class: "line" });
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
      width: (slot - 2).toFixed(1), height: h.toFixed(1), rx: 1, class: i === balance.series.length - 1 ? "f1" : "f0",
    });
  });
}

// Seven bars of steps, the last one (today or the last day) stronger.
function activityWidgetSvg(box, activity, label) {
  const W = widgetWidth(box), H = 56, pad = 2;
  const values = activity.series.map(s => s.value ?? 0);
  const most = Math.max(...values, 1);
  const slot = (W - 2 * pad) / values.length;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  values.forEach((v, i) => {
    const h = v / most * (H - 2 * pad);
    if (h <= 0) return;
    svg(root, "rect", {
      x: (pad + i * slot + 1).toFixed(1), y: (H - pad - h).toFixed(1),
      width: Math.max(1, slot - 2).toFixed(1), height: h.toFixed(1), rx: 1,
      class: i === values.length - 1 ? "f1" : "f0",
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
  if (points.length > 1) svg(root, "path", { d, class: "line" });
  svg(root, "circle", { cx: x(points.at(-1)).toFixed(1), cy: y(values.at(-1)).toFixed(1), r: 4, class: "dot" });
}

// The outline of the track, in a box that keeps its proportions.
function sessionWidgetSvg(box, session, label) {
  if (!session.track?.length) return;
  const W = widgetWidth(box), H = 56, pad = 4;
  const side = Math.min(W, H) - 2 * pad;
  const ox = (W - side) / 2, oy = (H - side) / 2;
  const root = svg(box, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });
  const d = session.track.map((p, i) =>
    (i ? "L" : "M") + (ox + p[0] * side).toFixed(1) + " " + (oy + p[1] * side).toFixed(1)).join("");
  svg(root, "path", { d, class: "line" });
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
    const { chart } = widgetCard(grid, name, value, [...older(home, n.date), `${n.start} – ${n.end}`].join(" · "), () => select("sleep"));
    later.push(() => nightWidgetSvg(chart, n, `${t("web.home_night")}: ${value}, ${n.start} – ${n.end}`));
  }
  if (name === "night_hr" && home.night_hr) {
    const m = home.night_hr;
    const value = `${number(m.value)} bpm`;
    const note = [...older(home, m.date), m.low != null ? t("web.home_band") : t("web.home_nights_known", { n: m.count })].join(" · ");
    const { chart } = widgetCard(grid, name, value, note, () => select("sleep"));
    later.push(() => metricWidgetSvg(chart, m, `${t("web.home_night_hr")}: ${value}`));
  }
  if (name === "night_hrv" && home.night_hrv) {
    const m = home.night_hrv;
    const value = `${number(m.value)} ms`;
    const note = [...older(home, m.date), m.low != null ? t("web.home_band") : t("web.home_nights_known", { n: m.count })].join(" · ");
    const { chart } = widgetCard(grid, name, value, note, () => select("sleep"));
    later.push(() => metricWidgetSvg(chart, m, `${t("web.home_night_hrv")}: ${value}`));
  }
  if (name === "breathing" && home.breathing) {
    const m = home.breathing;
    const value = t("web.per_minute", { value: number(m.value, 1) });
    const note = [...older(home, m.date), m.low != null ? t("web.home_band") : t("web.home_nights_known", { n: m.count })].join(" · ");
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

function renderWidgets(grid, home, kept) {
  grid.replaceChildren();
  const prefs = loadHomePrefs(), later = [];
  for (const name of prefs.order) if (!prefs.hidden.includes(name)) buildWidget(grid, name, home, kept, later);
  later.forEach(draw => draw());
}

// The "Customize" panel: one row per widget, with a checkbox and up/down buttons.
// Moving keeps the keyboard focus on the button that was used.
function renderCustomizePanel(panel, grid, home, kept, onDone) {
  panel.replaceChildren();
  const prefs = loadHomePrefs();
  for (const name of prefs.order) {
    const row = add(panel, "div", { className: "home-customize-row" });
    const label = add(row, "label");
    const box = add(label, "input", { type: "checkbox", checked: !prefs.hidden.includes(name) });
    add(label, "span", { textContent: t(HOME_TITLES[name]) });
    box.onchange = () => {
      const p = loadHomePrefs();
      p.hidden = box.checked ? p.hidden.filter(n => n !== name) : [...p.hidden, name];
      saveHomePrefs(p);
      renderWidgets(grid, home, kept);
    };
    for (const [dir, key, arrow] of [[-1, "web.home_up", "↑"], [1, "web.home_down", "↓"]]) {
      const btn = add(row, "button", { type: "button", textContent: arrow });
      btn.setAttribute("aria-label", `${t(key)}: ${t(HOME_TITLES[name])}`);
      btn.dataset.widget = name;
      btn.dataset.dir = String(dir);
      btn.disabled = dir < 0 ? prefs.order.indexOf(name) === 0 : prefs.order.indexOf(name) === prefs.order.length - 1;
      btn.onclick = () => {
        const p = loadHomePrefs();
        const i = p.order.indexOf(name), j = i + dir;
        if (j < 0 || j >= p.order.length) return;
        [p.order[i], p.order[j]] = [p.order[j], p.order[i]];
        saveHomePrefs(p);
        renderWidgets(grid, home, kept);
        renderCustomizePanel(panel, grid, home, kept, onDone);
        // At either end the button is disabled and cannot hold the focus: use the other one.
        const pair = d => panel.querySelector(`button[data-widget="${name}"][data-dir="${d}"]`);
        (pair(dir).disabled ? pair(-dir) : pair(dir)).focus();
      };
    }
  }
  const actions = add(panel, "div", { className: "row actions" });
  add(actions, "button", { className: "primary", textContent: t("web.home_done"), onclick: onDone });
  add(actions, "button", {
    textContent: t("web.home_reset"),
    onclick: () => {
      try { localStorage.removeItem("home"); } catch { /* ignore */ }
      renderWidgets(grid, home, kept);
      renderCustomizePanel(panel, grid, home, kept, onDone);
      panel.querySelector(".actions button:last-child").focus();
    },
  });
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

  // The header line: today's date in full, the last data when it is older,
  // and the "Customize" button at the right.
  const header = add(view, "div", { className: "row spread home-header" });
  const dateLine = add(header, "p", { className: "muted", textContent: longDay(home.today) });
  if (home.last && home.last < home.today)
    dateLine.textContent += " · " + t("web.home_last_data", { date: fullDay(home.last) });
  const customizeButton = add(header, "button", { textContent: t("web.home_customize") });

  // The panel that "Customize" opens, between the header and the sentences.
  const panel = add(view, "div", { className: "home-customize", hidden: true });

  // One or two plain sentences about the last night, in the language of the request.
  if (home.sentences?.length) {
    const card = add(view, "section", { className: "card sentences" });
    for (const sentence of home.sentences) add(card, "p", { textContent: sentence });
  }

  // The grid of widgets, in the order and with the hidden ones of the person.
  const grid = add(view, "div", { className: "widget-grid" });
  renderWidgets(grid, home, kept);

  const closePanel = () => {
    panel.hidden = true;
    customizeButton.hidden = false;
    customizeButton.focus();
  };
  customizeButton.onclick = () => {
    customizeButton.hidden = true;
    panel.hidden = false;
    renderCustomizePanel(panel, grid, home, kept, closePanel);
    panel.querySelector("input").focus();
  };

  // The existing cards, after the widgets.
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

async function showAsk(view) {
  if (!serial) return empty(view, "web.empty");
  const mine = request;
  let found;
  try { found = await api(`${base()}/ask`); } catch (e) { return say(e.message, true); }
  if (mine !== request) return;
  const card = add(view, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.ask") });
  add(card, "p", { className: "muted", textContent: t("web.ask.local_note") });
  let ticket = 0; // a late answer must never replace a newer one

  // The question field comes first; it is hidden when there is no local model.
  let ask = null;
  if (found.error) {
    add(card, "p", { className: "notice", textContent: found.error });
  } else {
    add(card, "label", { textContent: t("web.ask.question_label") });
    const question = add(card, "textarea", {
      className: "ask-question", rows: 3, maxLength: 2000,
      placeholder: t("web.ask.question_placeholder"), "aria-label": t("web.ask.question_label"),
    });
    let model = found.models.reduce((a, b) => a.size >= b.size ? a : b).name;
    let modelList = null;
    const row = add(card, "div", { className: "row" });
    const button = add(row, "button", { className: "primary", textContent: t("web.ask.send") });
    if (found.models.length > 1) {
      const label = add(row, "label", {}, t("web.ask.model") + " ");
      modelList = add(label, "select", { className: "ask-model" });
      found.models.forEach(item => add(modelList, "option", { value: item.name, textContent: item.name }));
      modelList.value = model;
      modelList.onchange = () => { model = modelList.value; };
    }
    ask = { question, button, model: () => modelList ? modelList.value : model };
    const examples = add(card, "div", { className: "row ask-examples" });
    for (const key of ["web.ask.example_sleep", "web.ask.example_activity", "web.ask.example_sessions"]) {
      add(examples, "button", { type: "button", textContent: t(key), onclick: () => { question.value = t(key); question.focus(); } });
    }
  }

  // The three menus always work, with or without a model, and answer at once when changed.
  if (ask) add(card, "h3", { className: "ask-menus", textContent: t("web.ask.menus") });
  const row = add(card, "div", { className: "row" });
  const metricList = add(add(row, "label", {}, t("web.ask.metric") + " "), "select", { className: "ask-choice", "aria-label": t("web.ask.metric") });
  const measureList = add(add(row, "label", {}, t("web.ask.measure") + " "), "select", { className: "ask-choice", "aria-label": t("web.ask.measure") });
  const periodList = add(add(row, "label", {}, t("web.period") + " "), "select", { className: "ask-choice", "aria-label": t("web.period") });
  for (const [id, text] of Object.entries(found.labels.metrics)) add(metricList, "option", { value: id, textContent: text });
  for (const period of found.periods) add(periodList, "option", { value: period.id, textContent: period.label });
  periodList.value = "last_7_days";
  const out = add(card, "div");

  const show = result => {
    const block = add(out, "div", { className: "ask-result" });
    add(block, "h3", { textContent: result.understood });
    const list = add(block, "ul", { className: "advice" });
    for (const item of result.items) {
      const li = add(list, "li", { className: item.level });
      if (item.level !== "info") add(li, "strong", { textContent: t(`web.level.${item.level}`) });
      const text = add(li, "p", { textContent: item.text + " " });
      if (item.source) add(text, "a", { href: item.source, target: "_blank", rel: "noreferrer", textContent: t("web.source") });
    }
  };
  const fillMeasures = metric => {
    // The measures menu only shows what the metric supports.
    const before = measureList.value;
    measureList.replaceChildren(...found.supported[metric].map(measure =>
      add(null, "option", { value: measure, textContent: found.labels.measures[measure] })));
    if (found.supported[metric].includes(before)) measureList.value = before;
  };
  const stillMine = (mineTicket, askedSerial, askedTab) =>
    mine === request && mineTicket === ticket && serial === askedSerial && current === askedTab;
  const answerMenus = async () => {
    const mineTicket = ++ticket, askedSerial = serial, askedTab = current;
    out.replaceChildren();
    try {
      const result = await api(`${base()}/answer`, {
        metric: metricList.value, measure: measureList.value, period: periodList.value,
      });
      if (!stillMine(mineTicket, askedSerial, askedTab)) return;
      show(result);
    } catch (e) {
      if (stillMine(mineTicket, askedSerial, askedTab)) say(e.message, true);
    }
  };
  metricList.onchange = () => { fillMeasures(metricList.value); answerMenus(); };
  measureList.onchange = answerMenus;
  periodList.onchange = answerMenus;
  fillMeasures(metricList.value);
  answerMenus(); // the first choice is answered too: a menu says nothing when its value does not change

  if (ask) ask.button.onclick = async () => {
    const mineTicket = ++ticket, askedSerial = serial, askedTab = current;
    ask.button.disabled = true;
    ask.button.textContent = t("web.ask.thinking");
    out.replaceChildren();
    try {
      const result = await api(`${base()}/ask`, { question: ask.question.value, model: ask.model() });
      if (!stillMine(mineTicket, askedSerial, askedTab)) return;
      if (result.calculations.length) {
        result.calculations.forEach(show);
        // The menus take the first calculation: a misread question is corrected with one click.
        const first = result.calculations[0];
        metricList.value = first.metric;
        fillMeasures(first.metric);
        measureList.value = first.measure;
        periodList.value = first.period;
      } else {
        add(out, "p", { className: "notice", textContent: t("web.ask.not_measured") });
      }
      add(out, "p", { className: "muted small", textContent: t("web.ask.model_used", { model: result.model }) });
      const details = add(out, "details", { className: "ask-received" });
      add(details, "summary", { textContent: t("web.ask.received") });
      add(details, "pre", { className: "ask-facts", textContent: result.sent });
    } catch (e) {
      if (stillMine(mineTicket, askedSerial, askedTab)) say(e.message, true);
    } finally {
      // Even when the menus were used meanwhile: this button belongs to this page only.
      ask.button.disabled = false;
      ask.button.textContent = t("web.ask.send");
    }
  };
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

/** What belongs to this app and not to the watch: it is there without a watch too. */
function showApp(page) {
  const card = add(page, "section", { className: "card" });
  add(card, "h3", { textContent: t("web.app") });
  const fields = add(card, "div", { className: "fields" });
  const restart = () => {
    sessionStorage.setItem("tab", "settings"); // come back here
    location.reload();
  };
  const choice = (key, values, value, change) => {
    const label = add(fields, "label", {}, add(null, "span", { textContent: t(key) }));
    const list = add(label, "select");
    for (const [id, text] of Object.entries(values)) add(list, "option", { value: id, textContent: text });
    list.value = value;
    list.onchange = () => change(list.value);
  };
  choice("web.language", about.languages, lang, value => {
    localStorage.setItem("language", value);
    restart();
  });
  if (!about.bluetooth) return;
  const routes = { auto: t("web.route.auto"), usb: t("web.route.usb") };
  choice("web.route", routes, cableOnly() ? "usb" : "auto", value => {
    localStorage.setItem("route", value);
    restart();
  });
  const paired = devices.some(d => d.bluetooth);
  add(card, "p", { className: "muted small", textContent: t(paired ? "web.bluetooth_note" : "web.bluetooth_pair") });
}

async function showSettings(page) {
  showApp(page);
  const view = add(page, "div");
  showBackup(page);
  const mine = request;
  if (serial) await showStartDate(page);
  if (mine !== request) return;
  if (!device()?.connected) return empty(view, "web.settings_offline").classList.add("spaced");
  if (busy) return empty(view, "web.settings_busy").classList.add("spaced"); // shown again when the copy ends
  const found = await api(`${base()}/settings`);
  if (mine !== request) return;
  if (!found.length) return empty(view, "web.no_settings").classList.add("spaced");
  const changes = {}, saveText = n => n ? t("web.save_changes", { n }) : t("web.save");
  const bar = add(null, "div", { className: "row spaced" });
  const save = add(bar, "button", { className: "primary", textContent: t("web.save"), disabled: true });
  add(bar, "p", { className: "muted", textContent: t("web.backup") });
  for (const [group, present] of Map.groupBy(found, s => s.group)) {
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
      input.addEventListener("input", () => {
        input.value === s.value ? delete changes[key] : changes[key] = input.value;
        label.classList.toggle("changed", key in changes);
        const count = Object.keys(changes).length;
        save.textContent = saveText(count);
        save.disabled = !count || !!view.querySelector(":invalid");
      });
    }
  }
  view.append(bar);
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
const TABS = {
  overview: showOverview, sleep: showSleep, activity: showActivity, sessions: showSessions,
  report: showReport, ask: showAsk, settings: showSettings,
};
function mark(tab) {
  current = tab;
  weightOpen = false; // a tab change leaves the weight view
  for (const b of $("tabs").children) b.setAttribute("aria-selected", b.dataset.tab === tab);
}
function select(tab) {
  mark(tab);
  return open(() => TABS[tab]($("view")));
}

const device = () => devices.find(d => d.serial === serial);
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
  if (!device()) serial = (devices.find(d => d.connected) ?? devices[0])?.serial ?? null;
  const list = $("device");
  list.hidden = devices.length < 2;
  list.replaceChildren(...devices.map(d => add(null, "option", { value: d.serial, textContent: `${d.name} (${d.serial})` })));
  list.value = serial;
  const d = device();
  const parts = !d?.connected ? [t(wireless(d) ? "web.wireless" : "web.offline")] : d.error ? [d.error] : [
    devices.length < 2 && d.name, d.battery != null && t("web.battery", { percent: d.battery }),
    d.clock && t("web.clock", { time: `${fullDay(d.clock)}, ${time(d.clock)}` }),
  ];
  $("watch").textContent = parts.filter(Boolean).join(" · ");
  showSync();
  if (d?.syncing && !busy) follow({ running: true, files: 0 }); // started before this page was loaded
}
function showSync() {
  const d = device();
  $("device").disabled = busy;
  $("sync").disabled = busy || !(d?.connected || wireless(d));
  if (!busy) $("sync").textContent = t(wireless(d) ? "web.sync_bluetooth" : "web.sync");
}
/** Show a copy that runs on the computer until it ends. A first copy over Bluetooth takes minutes. */
async function follow(state) {
  busy = true;
  showSync();
  try {
    while (state.running) {
      $("sync").textContent = t("web.syncing", { n: state.files });
      if (state.bluetooth) $("watch").textContent = t("web.syncing_bluetooth");
      await new Promise(done => setTimeout(done, 1000));
      state = await api(`${base()}/sync`);
    }
    busy = false;
    await reload(); // after a failure too: the files copied before it are kept
    if (state.error) throw new Error(state.error);
    const { copied, drift, zone } = state;
    const fixed = drift == null ? t("web.clock_unknown") : zone ? t("web.zone_fixed")
      : Math.abs(drift) > 2 ? t("web.clock_fixed", { gap: gap(drift) }) : t("web.clock_right");
    say(t("web.synced", { n: copied }) + " " + fixed);
  } catch (e) { say(e.message, true); }
  busy = false;
  showSync();
  refresh();
}
async function reload() {
  history = serial ? await api(`${base()}/history`) : EMPTY;
  // After a weigh-in or a removal, stay on the view where it was done.
  if (weightOpen && current === "overview") return open(() => showWeight($("view")));
  await select(current);
}

$("sync").onclick = async () => {
  busy = true;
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
};
$("device").setAttribute("aria-label", t("web.device"));
$("device").onchange = async () => {
  serial = $("device").value;
  try { await reload(); } catch (e) { say(e.message, true); }
  refresh();
};
for (const tab in TABS) {
  const b = add($("tabs"), "button", { textContent: t(`web.${tab}`), onclick: () => select(tab) });
  b.dataset.tab = tab;
  b.setAttribute("role", "tab");
}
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
