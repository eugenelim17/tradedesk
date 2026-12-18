const state = JSON.parse(document.getElementById("state").textContent);
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = (text) =>
  String(text ?? "").replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
  );
const paths = {
  sun: "M2 17h20M4 21h16M7 17a5 5 0 0 1 10 0M12 2v5m-3-3 3-3 3 3M3 9l2 2m14 0 2-2M1 14h2m18 0h2",
  pie: "M10 3a9.3 9.3 0 1 0 11 11H10ZM14 2v8h8a8.5 8.5 0 0 0-8-8Z",
  flask: "M8 3h8M10 3v6L3.5 19a1.4 1.4 0 0 0 1.2 2h14.6a1.4 1.4 0 0 0 1.2-2L14 9V3M7.5 13.5h9",
  pulse: "M2 12h5l3.5-9 4 18 3.5-9h4",
  info: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0M12 11v5m0-9v.5",
  question: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0M9.2 9a2.9 2.9 0 1 1 4 2.5q-1.2.5-1.2 2M12 17v.2",
  shield: "M12 2 4 5.5V11q0 7 8 11 8-4 8-11V5.5ZM8.5 11.5l2.5 2.4 4.7-4.9",
  clock: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0M12 6.5V12l3.5 2",
  search: "M17.6 10a7.6 7.6 0 1 1-15.2 0 7.6 7.6 0 0 1 15.2 0M15.7 15.6 21.4 21.3",
  left: "m14.5 6-6 6 6 6",
  right: "m9.5 6 6 6-6 6",
  down: "m6 9.5 6 6 6-6",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  diagonal: "m6 18 12-12M7 6h11v11",
  sort: "M12 3v18m-6-6 6 6 6-6",
  cross: "M6 6l12 12M18 6 6 18",
  star: "m12 2.3 3.1 6.3 6.9 1-5 4.9 1.2 6.8-6.2-3.2-6.2 3.2L7 14.5 2 9.6l6.9-1Z",
  calendar:
    "M5.2 5h13.6A2.2 2.2 0 0 1 21 7.2v11.6a2.2 2.2 0 0 1-2.2 2.2H5.2A2.2 2.2 0 0 1 3 18.8V7.2A2.2 2.2 0 0 1 5.2 5ZM7.5 2.5v5m9-5v5M3 10.5h18",
  download: "M12 3v12m-5-5 5 5 5-5M4 15v4a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-4",
  refresh: "M20.5 9A9 9 0 0 0 5 6.5L3 9m0-5v5h5m-4.5 6A9 9 0 0 0 19 17.5l2-2.5m0 5v-5h-5",
  bars: "M4 21v-8m7.8 8V3m8.2 18V8",
  check: "m5 12 4 4L19 6",
  play: "M6 4v16l13-8Z",
  pause: "M8 5v14M16 5v14",
  list: "M4 6h1m4 0h12M4 12h1m4 0h12M4 18h1m4 0h12",
  eye: "M2 12q10-15 20 0-10 15-20 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  cash: "M19 8V5H5a2 2 0 1 0 0 4h16v11H5a2 2 0 0 1-2-2V7m18 6h-5v3h5",
  filter: "M3 6h4m4 0h10M3 18h10m4 0h4M7 4h4v4H7zm6 12h4v4h-4z",
  flag: "M5 22V4M5 4q4-3 8 0t7 0v10q-3 3-7 0t-8 0",
};
function icon(id, size = 17, className = "") {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true" class="ico ${className}" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[id]}"/></svg>`;
}
const moneyFormat = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (x) => (x == null ? "—" : moneyFormat.format(x));
const pct = (x, d = 2) => (x == null ? "—" : (x * 100).toFixed(d) + "%");
const sign = (x) => (x > 0 ? "+" : x < 0 ? "−" : "");
const delta = (v, d = 2) => (v == null ? "—" : sign(v) + pct(Math.abs(v), d));
const tone = (x) => (x > 0 ? "up" : x < 0 ? "down" : "muted");
const net = (v) => sign(v) + money(Math.abs(v));
const compact = (v) =>
  v == null
    ? "—"
    : new Intl.NumberFormat("en-US", {
        notation: "compact",
        style: "currency",
        currency: "USD",
        maximumFractionDigits: 1,
      }).format(v);
const dt = (s, style = "short") =>
  !s
    ? "—"
    : new Date(s + "T12:00:00Z").toLocaleDateString("en-US", {
        timeZone: "UTC",
        month: style === "full" ? "long" : "short",
        day: "numeric",
        weekday: style === "full" ? "long" : undefined,
        year: style === "short" ? undefined : "numeric",
      });
const sections = {
  brief: ["Morning brief", "sun"],
  portfolio: ["Portfolio", "pie"],
  research: ["Research", "flask"],
  activity: ["Activity", "pulse"],
};
const fake = state.mode === "demo";
const benchmark = fake ? "Demo index" : "VTI";
const days = state.days;
const latest = days.length - 1;
const expires = Date.parse(state.freshUntil);
const stale = () => !fake && (state.stale || !Number.isFinite(expires) || Date.now() >= expires);
const degraded = (d) => Boolean(d.missing || (d === days[latest] && (stale() || state.hold)));
const scored = (t) => t.growth != null && !["Failed", "Incomplete", "Running"].includes(t.status);
const storageName = "tradedesk." + state.mode + ".starred";
const allTrials = [...state.lab.runs, ...state.lab.prior];
let starred = new Set();
try {
  starred = new Set(JSON.parse(localStorage.getItem(storageName) || "[]"));
} catch {}
for (const d of days) {
  d.ranks = d.ranks.map(([id, price, change, vol, recent, cap, turnover, rank, action, why]) => {
    const [symbol, name, sector, size] = state.assets[id];
    return {
      symbol,
      name,
      sector,
      size,
      price,
      change,
      vol,
      recent,
      cap,
      turnover,
      rank,
      action,
      reason: state.messages[why],
    };
  });
  d.bySymbol = new Map(d.ranks.map((r) => [r.symbol, r]));
}
let idx = latest,
  section = "brief",
  query = "",
  filter = "all",
  order = "rank",
  asc = true,
  count = 20,
  period = 60;
let trialGroup = "tested",
  trialSort = "default",
  activityType = "all",
  busy = false,
  chartNo = 0;
const current = () => days[idx];
const status = (r) =>
  degraded(current()) && ["Buy", "Sell", "Hold"].includes(r.action) ? "Review" : r.action;
function maskExpired() {
  const d = days[latest];
  if (!degraded(d) || d.masked) return false;
  d.masked = true;
  d.orders = [];
  for (const r of d.ranks) {
    if (["Buy", "Sell", "Hold"].includes(r.action)) {
      r.action = "Review";
      r.reason = "Historical snapshot only. Verify current prices before reviewing this signal";
    }
  }
  return true;
}
function exitLabel(position, day) {
  if (degraded(day) && (position.exiting || position.due === day.next)) return "Exit alert";
  return position.exiting ? "Next open" : dt(position.due, "year");
}
const label = (v) => `<span class="chip c-${esc(v.toLowerCase())}">${esc(v)}</span>`;
const modeTitle = fake ? "Fictional demo" : "Paper only";
const bySymbol = (sym) => current().bySymbol.get(sym);
const box = (title, value, detail = "") =>
  `<div class="metric"><span>${title}</span><b>${value}</b>${detail ? `<small>${detail}</small>` : ""}</div>`;
const empty = (title, detail, glyph = "list") =>
  `<div class="empty">${icon(glyph, 25)}<strong>${esc(title)}</strong><span>${esc(detail)}</span></div>`;
function initials(row) {
  let code = 0;
  for (const c of row.symbol) code = code * 31 + c.charCodeAt(0);
  const letters = row.symbol.replace(/[-.].*/, "").slice(0, 2);
  return `<span aria-hidden="true" class="mark hue${code % 7}">${esc(letters)}</span>`;
}
function ticker(row) {
  return `<button class="ticker" data-stock="${esc(row.symbol)}" aria-label="View ${esc(row.symbol)} details">${initials(row)}
    <span><strong>${esc(row.symbol)}</strong><small title="${esc(row.name)}">${esc(row.name)}</small></span></button>`;
}
function star(sym) {
  const saved = starred.has(sym);
  const title = (saved ? "Unsave " : "Save ") + sym;
  return `<button type="button" class="star iconbtn ${saved ? "saved" : ""}" aria-pressed="${saved}" aria-label="${esc(title)}" title="${esc(title)}" data-star="${esc(sym)}">${icon("star", 17)}</button>`;
}
function series(symbol, total = 60) {
  const out = [];
  let factor = 1;
  for (let i = idx; i >= 0 && out.length < total; i--) {
    const day = days[i],
      price = day.bySymbol.get(symbol)?.price;
    if (price == null) break;
    out.push([day.date, price / factor]);
    factor *= day.splits[symbol] || 1;
  }
  return out.reverse();
}
function graph(data, opts = {}) {
  const {
    mini = false,
    dark = false,
    height = 170,
    width = 640,
    moneyAxis = true,
    title = "History",
    seriesNames = [],
  } = opts;
  if (data.length < 2) return mini ? "—" : '<div class="empty">History starts at this close.</div>';
  const id = "line" + ++chartNo,
    values = data.flatMap((row) => row.slice(1));
  let lo = Math.min(...values),
    hi = Math.max(...values);
  const span = hi - lo || Math.max(1, Math.abs(lo * 0.01));
  lo -= span * 0.09;
  hi += span * 0.09;
  const pad = mini ? 2 : 6;
  const y = (v) => pad + ((height - 2 * pad) * (hi - v)) / (hi - lo);
  const x = (i) => pad + ((width - pad * 2) * i) / (data.length - 1);
  const point = (v, i) => x(i).toFixed(2) + "," + y(v).toFixed(2);
  const path = (k) => data.map((row, i) => (i ? "L" : "M") + point(row[k], i)).join(" ");
  const color = mini ? (data.at(-1)[1] >= data[0][1] ? "#10977a" : "#d85268") : dark ? "#aab8ff" : "#504ad7";
  const lines = [0.06, 0.5, 0.94].map((f) => f * height);
  const grid = mini
    ? ""
    : lines.map((v) => `<line x1="0" x2="${width}" y1="${v}" y2="${v}" class="gridline"/>`).join("");
  const secondary =
    data[0].length > 2 ? `<path d="${path(2)}" class="refline" vector-effect="non-scaling-stroke"/>` : "";
  const last = data.at(-1);
  const dot = mini
    ? ""
    : `<circle cx="${x(data.length - 1)}" cy="${y(last[1])}" r="3.7" fill="${color}" stroke="${dark ? "#20294f" : "white"}" stroke-width="1.5"/>`;
  const svg = `<svg role="img" aria-label="${esc(title)}" class="${mini ? "spark" : "curve"}" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">
    <defs><linearGradient id="${id}" x1="0%" y1="0%" x2="0%" y2="100%"><stop offset="0%" stop-color="${color}" stop-opacity="${mini ? 0.15 : 0.26}"/><stop offset="100%" stop-color="${color}" stop-opacity="0.015"/></linearGradient></defs>
    ${grid}<path d="${path(1)} L${x(data.length - 1)},${height} L${x(0)},${height} Z" fill="url(#${id})"/>
    ${secondary}<path d="${path(1)}" fill="none" stroke="${color}" stroke-width="${mini ? 1.5 : 2.25}" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>${dot}</svg>`;
  if (mini) return svg;
  const ticks = [0, 0.5, 1].map((p) => data[Math.round(p * (data.length - 1))][0]);
  const long = ticks[0].slice(0, 4) !== ticks.at(-1).slice(0, 4);
  const tip = esc(JSON.stringify({ data, seriesNames, moneyAxis, long }));
  return `<div class="plot" data-chart="${tip}" style="--h:${height}px" tabindex="0" aria-label="${esc(title)}. Use arrow keys to inspect prices.">
    ${svg}<div class="cursor" hidden></div><div role="status" class="chart-tip" hidden></div>
    <div class="ticks">${ticks.map((s) => `<span>${long ? s.slice(0, 4) : dt(s)}</span>`).join("")}</div></div>`;
}
function inspectChart(el, i) {
  const { data, seriesNames, moneyAxis, long } = JSON.parse(el.dataset.chart);
  i = Math.max(0, Math.min(i, data.length - 1));
  el.dataset.point = i;
  const row = data[i],
    percent = (i / (data.length - 1)) * 100,
    tip = $(".chart-tip", el);
  tip.innerHTML =
    `<b>${dt(row[0], long ? "year" : "short")}</b>` +
    row
      .slice(1)
      .map(
        (v, j) =>
          `<span>${esc(seriesNames[j] || "Close")} <strong>${moneyAxis ? money(v) : delta(v)}</strong></span>`,
      )
      .join("");
  tip.hidden = false;
  tip.style.left =
    Math.min(
      Math.max(0, (el.offsetWidth * percent) / 100 + (percent > 50 ? -tip.offsetWidth - 8 : 8)),
      el.offsetWidth - tip.offsetWidth,
    ) + "px";
  const cursor = $(".cursor", el);
  cursor.hidden = false;
  cursor.style.left = percent + "%";
}
function clearChart(el) {
  if (el) for (const child of $$(".cursor,.chart-tip", el)) child.hidden = true;
}
function legend(series, dark = false) {
  return `<div class="legend${dark ? " inverse" : ""}">${series.map(([key, val], i) => `<span><i class="${i ? "ref" : ""}"></i>${esc(key)} ${val ? `<b>${esc(val)}</b>` : ""}</span>`).join("")}</div>`;
}
