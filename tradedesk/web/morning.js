function mainHeader() {
  const day = current(),
    ranked = day.ranks.filter((r) => r.rank).length;
  const supporting = {
    brief: `${dt(day.date, "full")} <span class="bullet">·</span> ${ranked} stocks ranked`,
    portfolio: `${dt(day.date, "full")} <span class="bullet">·</span> Simulated account in USD`,
    research: fake
      ? "Five rules compared on the same fictional market"
      : "Strategy tests on the same 2015–2024 history",
    activity: `Paper decisions and fills through ${dt(day.date, "year")}`,
  };
  let choices = days
    .map(
      (d, i) =>
        `<option value="${i}" ${i === idx ? "selected" : ""}>${dt(d.date, "year")}${d.orders.length ? " · Entry decisions" : d.fills.length ? " · Fills" : ""}</option>`,
    )
    .reverse()
    .join("");
  const dates = `<div class="date-control">
    <button class="iconbtn" data-step="-1" aria-label="Previous session" ${idx ? "" : "disabled"}>${icon("left", 16)}</button>
    <label>${icon("calendar")}${dt(day.date, "year")}${icon("down", 13)}
    <select id="session" aria-label="Market session">${choices}</select></label>
    <button class="iconbtn" data-step="1" aria-label="Next session" ${idx < latest ? "" : "disabled"}>${icon("right", 16)}</button>
  </div>`;
  const refresh =
    state.canRefresh && section === "brief"
      ? `<button class="btn light refresh" data-api="refresh" title="Check for a new public archive" aria-label="Refresh prices">${icon("refresh")}</button>`
      : "";
  return `<div class="pagehead"><div><h1>${sections[section][0]}</h1><p>${supporting[section]}</p></div>
  <div class="actions">${section === "research" ? "" : dates}${refresh}
  <button class="btn ${section === "brief" ? "primary" : "light"}" data-export="${section}">${icon("download", 16)}${section === "brief" ? "Export brief" : "Export CSV"}</button></div></div>`;
}
function banner() {
  const d = current(),
    history = idx !== latest;
  let msg = "",
    theme = "",
    glyph = "clock",
    jump = "";
  if (section !== "research") {
    if (history) {
      theme = "info";
      msg = `<strong>Session replay</strong> Decisions reflect the ${dt(d.date)} close only.`;
      jump = "<button data-latest>Back to latest " + icon("arrow", 14) + "</button>";
    } else if (fake) {
      theme = "demo";
      glyph = "play";
      msg =
        '<strong>Interview demo</strong> Fictional companies and simulated trades. <button class="proof-link" data-proof="0">Compare two fills</button>';
      const firstBuy = days.findLastIndex((d) => d.orders.length);
      if (firstBuy >= 0)
        jump = `<button data-jump="${firstBuy}">Replay an entry day ${icon("arrow", 14)}</button>`;
    } else if (stale()) {
      const missing = state.expected !== d.date ? ` Expected ${dt(state.expected)} or later.` : "";
      msg = `<strong>Delayed data</strong> Showing the ${dt(d.date)} close.${missing} New entries are blocked.`;
    } else if (d.missing || !d.timely) {
      msg = `<strong>Watchlist only</strong> ${d.missing ? "Incomplete price coverage." : "The 7 a.m. Eastern cutoff passed."} New entries are blocked.`;
    }
    if (d.paused) msg = `<strong>Risk pause</strong> No new positions since ${dt(d.paused, "year")}.`;
  }
  return (
    (msg ? `<div class="banner ${theme}">${icon(glyph, 17)}<div>${msg}</div>${jump}</div>` : "") +
    (state.hold
      ? `<div role="alert" class="banner">${icon("shield")}<div><strong>Update on hold</strong> ${esc(state.hold)}</div></div>`
      : "") +
    (state.warnings || [])
      .map((w) => `<div class="banner">${icon("info")}<div>${esc(w)}</div></div>`)
      .join("")
  );
}
function strategyCard() {
  const d = current(),
    history = days.slice(Math.max(0, idx - 54), idx + 1).map((x) => [x.date, x.market, x.avg]);
  const gate = degraded(d)
    ? "Signals on hold"
    : d.paused
      ? "Risk pause"
      : !d.trend
        ? "Market filter closed"
        : d.orders.length
          ? "Entry day"
          : "Market filter open";
  const line = d.trend ? "above" : "below";
  const difference = Math.abs(d.market / d.avg - 1);
  return `<article class="strategy card">
    <div class="eyebrow">${icon("shield", 16)} Baseline strategy</div>
    <h2>Guarded low volatility</h2>
    <div class="gate"><i class="${d.trend && !d.paused && !degraded(d) ? "on" : ""}"></i> ${gate}</div>
    ${graph(history, { width: 330, height: 104, dark: true, title: "Market price and moving average", seriesNames: [benchmark, "200-day average"] })}
    ${legend(
      [
        [benchmark, d.market.toFixed(2)],
        ["200-day avg", d.avg.toFixed(2)],
      ],
      true,
    )}
    <div class="card-note">${esc(benchmark)} closed ${pct(difference, 1)} ${line} its average. ${degraded(d) ? "Review the latest verified close." : d.trend ? (d.orders.length ? `${d.orders.length} simulated buys queued.` : "Entries require a month-end review.") : "No new paper buys."}</div>
    <button data-info="strategy" class="link white">View rules ${icon("arrow", 15)}</button>
  </article>`;
}
function accountCard() {
  const d = current();
  return `<article class="card sidecard">
  <div class="cardtop"><h2>Paper portfolio</h2><a class="iconbtn" href="#portfolio" aria-label="Open portfolio">${icon("diagonal", 19)}</a></div>
  <div class="balance">${money(d.nav)}</div>
  <span class="daily ${tone(d.change)}">${net(d.change)} (${delta(d.change / (d.nav - d.change))}) <span class="muted">this session</span></span>
  <div class="allocation" aria-label="${pct(d.held / d.nav, 1)} invested"><div style="width:${(d.held / d.nav) * 100}%"></div></div>
  <div class="split"><span>${d.positions.length} holdings</span><span>${pct(d.cash / d.nav, 1)} cash</span></div>
  <a class="subline" href="#activity">${icon("calendar", 16)} ${d.orders.length ? "Next open" : "Month-end review"} <b>${dt(d.orders.length ? d.next : d.review, "year")}</b>${icon("right", 14)}</a>
  </article>`;
}
function queueCard() {
  const lab = state.lab,
    done = lab.runs.filter(scored).length;
  return `<a class="card sidecard queue" href="#research"><div class="cardtop">
    <h2>${icon("flask", 19)} Research lab</h2>${icon("arrow", 17)}</div>
    <p>${fake ? "Compare five simulated strategies." : lab.unverified ? "Research verification pending." : `${done} challengers scored · ${lab.remaining} queued`}</p>
    ${fake ? "" : `<div class="allocation"><div style="width:${(100 * done) / Math.max(1, done + lab.remaining)}%"></div></div>`}
    </a>`;
}
function morning() {
  return `<div class="layout">
    <article class="card rankings">
      <div class="rank-title"><h2>Stock rankings</h2>
        <label class="searchbox">${icon("search")}<input id="search" value="${esc(query)}" autocomplete="off" spellcheck="false" type="search" placeholder="Search stocks" aria-label="Search stocks"></label>
      </div>
      <div class="filters" id="stock-filters"></div>
      <div id="rank-table"></div>
    </article>
    <aside>${strategyCard()}${accountCard()}${queueCard()}</aside>
  </div>`;
}
function stocks() {
  const rows = current().ranks;
  const groups = {
    all: ["Ranked", (r) => r.rank],
    setups: ["Setups", (r) => current().watch.items.some((w) => w.symbol === r.symbol)],
    saved: ["Saved", (r) => starred.has(r.symbol)],
    held: ["Held", (r) => current().positions.some((p) => p.symbol === r.symbol)],
    excluded: ["Excluded", (r) => !r.rank],
  };
  const search = query.trim().toLowerCase();
  $("#stock-filters").innerHTML = Object.entries(groups)
    .map(
      ([key, [title, match]]) =>
        `<button data-filter="${key}" aria-pressed="${key === filter}">${key === "saved" ? icon("star", 14) : ""}${title}<span>${rows.filter(match).length}</span></button>`,
    )
    .join("");
  const rowsFound = rows.filter(
    (r) =>
      (filter === "all" && search ? true : groups[filter][1](r)) &&
      [r.symbol, r.name, r.sector].some((t) => t.toLowerCase().includes(search)),
  );
  if (filter === "setups") return setupTable(new Set(rowsFound.map((r) => r.symbol)));
  rowsFound.sort((a, b) => {
    let x = a[order],
      y = b[order];
    if (x == null || y == null) return (x == null) - (y == null);
    if (x === y) return 0;
    return (asc ? 1 : -1) * (x > y ? 1 : -1);
  });
  const th = (
    text,
    key,
    cls = "",
  ) => `<th class="${cls} ${key === order ? "accent" : ""}" scope="col" aria-sort="${key === order ? (asc ? "ascending" : "descending") : "none"}">
    <button data-sort="${key}">${text}${key === order ? icon("sort", 13, asc ? "flip" : "") : ""}</button></th>`;
  const visible = rowsFound.slice(0, count);
  if (!visible.length) {
    let text = "Try another symbol, company or sector.";
    if (!search && filter === "saved")
      text = "Select the star beside any company to keep it here on this device.";
    if (!search && filter === "held")
      text = "The paper account is in cash. Check the market filter and month-end decision.";
    $("#rank-table").innerHTML = empty(
      !search && filter === "saved"
        ? "No saved stocks yet"
        : !search && filter === "held"
          ? "No holdings"
          : "No stocks found",
      text,
      "search",
    );
    return;
  }
  $("#rank-table").innerHTML = `<table class="stocks"><thead><tr>
    <th class="pin" aria-label="Save"></th>${th("#", "rank", "number")}${th("Stock", "symbol", "left")}
    ${th("Price", "price")}${th("1D", "change", "move")}<th class="mini">20D trend</th>${th("Volatility", "vol", "risk")}
    <th class="signal">Signal</th><th class="nudge" aria-hidden="true"></th></tr></thead>
    <tbody>${visible
      .map(
        (r) => `<tr data-stock="${esc(r.symbol)}">
      <td class="pin">${star(r.symbol)}</td><td class="number muted">${r.rank ?? "—"}</td>
      <td class="left name">${ticker(r)}</td>
      <td>${money(r.price)}<small class="mobile ${tone(r.change)}">${delta(r.change)}</small></td>
      <td class="move ${tone(r.change)}">${delta(r.change)}</td>
      <td class="mini">${graph(series(r.symbol, 20), { width: 88, height: 32, mini: true, title: r.symbol + " recent closes" })}</td>
      <td class="risk">${pct(r.vol, 1)}</td><td class="signal">${label(status(r))}</td>
      <td class="nudge">${icon("right", 15)}</td></tr>`,
      )
      .join("")}</tbody>
  </table><div class="tablefoot"><span>Showing ${visible.length} of ${rowsFound.length}</span>
    ${visible.length < rowsFound.length ? `<button data-more class="link">Show more ${icon("down", 15)}</button>` : ""}
  </div>`;
}
