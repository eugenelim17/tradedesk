function logRows() {
  const entries = [];
  for (let i = idx; i >= 0; i--) {
    const d = days[i],
      add = (kind, title, description, symbol = "", amount = "") =>
        entries.push({ i, date: d.date, kind, title, description, symbol, amount });
    if (d.paused === d.date) add("Risk", "Risk pause", "The account closed at least 8% below its peak.");
    if (d.review === d.date)
      add(
        "Review",
        "Month-end review",
        degraded(d)
          ? "Historical snapshot. Check the latest verified report."
          : d.orders.length
            ? `${d.orders.length} new paper instructions for ${dt(d.next)}.`
            : !d.timely
              ? "Historical catch-up. No new entries."
              : !d.trend
                ? "Market filter closed. No new entries."
                : "No qualifying orders.",
      );
    for (const o of d.orders)
      add(
        "Order",
        "Paper buy queued",
        `${o.qty} shares · ${dt(d.next)} open · limit includes fees`,
        o.symbol,
        money(o.limit),
      );
    for (const s of d.cancelled)
      add("Order", "Buy cancelled", "Opening fill failed the prior instruction.", s);
    for (const f of d.fills) {
      const side = {
        buy: "Bought",
        time: "Scheduled exit",
        stop: "Stop exit",
        pause: "Risk exit",
        acquisition: "Acquisition",
      }[f.kind];
      add(
        "Fill",
        side,
        `${f.qty} shares at ${money(f.price)} · ${money(f.cost)} cost`,
        f.symbol,
        net((f.kind === "buy" ? -1 : 1) * f.qty * f.price - f.cost),
      );
    }
    if (d.earned) add("Income", "Distribution accrued", "Recorded as a receivable.", "", money(d.earned));
    add(
      "Close",
      "Daily close",
      `${d.ranks.filter((r) => r.rank).length} ranked · ${d.positions.length} held · ${!d.timely ? "historical only" : d.trend ? "market filter open" : "market filter closed"}`,
      "",
      money(d.nav),
    );
  }
  return entries.filter((e) => activityType === "all" || e.kind === activityType);
}
function activity() {
  const logs = logRows();
  return `<article class="card"><div class="cardtop padrow"><h2>Paper ledger</h2>
    <select class="choice" id="activity-type" aria-label="Activity type">${[
      ["all", "All events"],
      ["Review", "Monthly reviews"],
      ["Order", "Orders"],
      ["Fill", "Fills"],
      ["Risk", "Risk"],
      ["Income", "Income"],
      ["Close", "Daily closes"],
    ]
      .map(([v, n]) => `<option value="${v}" ${activityType === v ? "selected" : ""}>${n}</option>`)
      .join("")}</select>
    </div>${
      logs.length
        ? `<div class="logbook">${logs
            .map(
              (r) => `<button data-jump="${r.i}" class="record">
      <span class="logdate">${dt(r.date, "year")}</span>
      <span class="logmark ${r.kind}">${icon({ Order: "flag", Fill: "check", Review: "calendar", Risk: "shield", Income: "cash", Close: "pulse" }[r.kind], 17)}</span>
      <span class="logtext"><b>${r.title} ${esc(r.symbol)}</b><small>${esc(r.description)}</small></span><b>${r.amount}</b>${icon("right", 15)}
    </button>`,
            )
            .join("")}</div>`
        : empty("No events in this category", "Select all events to see earlier daily closes.")
    }</article>`;
}
const dialog = $("#details");
function showDialog(html) {
  dialog.innerHTML = `<div class="dialog-shell"><button class="iconbtn dialog-close" data-dismiss aria-label="Close details">${icon("cross", 20)}</button>${html}</div>`;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
function stockDialog(sym) {
  const d = current(),
    row = bySymbol(sym);
  if (!row) return;
  const p = d.positions.find((p) => p.symbol === sym),
    o = d.orders.find((o) => o.symbol === sym);
  const data = series(sym, 60);
  const reason =
    status(row) === "Review"
      ? "Historical position or order. Refresh the snapshot before reviewing a new decision."
      : row.reason;
  const allocation = o
    ? `<h3>Paper entry · ${dt(d.next)}</h3>
    ${pairs([
      ["Shares", o.qty],
      ["Maximum per share, including costs", money(o.limit)],
      ["Reserved", money(o.qty * o.limit)],
    ])}
    <p class="note">Cancel if the next opening fill including costs exceeds the cap. No intraday retries.</p>`
    : p
      ? `<h3>Paper holding</h3>${pairs([
          ["Shares", p.qty],
          ["Cost per share", money(p.basis)],
          ["Closing trigger", money(p.stop)],
          ["Planned exit", exitLabel(p, d)],
        ])}`
      : "";
  const action = status(row);
  const setup = d.watch.items.find((item) => item.symbol === sym);
  showDialog(`<div class="dialog-top">${initials(row)}<div><h2 id="dialog-title">${esc(sym)}</h2><p>${esc(row.name)}</p></div>${star(sym)}</div>
    <p class="note">${esc(row.sector || "Unverified sector")} ${row.size ? "· " + esc(row.size) + " cap" : ""} · ${dt(d.date, "year")}</p>
    <div class="quote">${money(row.price)} <span class="${tone(row.change)}">${delta(row.change)} 1D</span></div>
    ${graph(data, { height: 155, width: 460, title: sym + " closing price", seriesNames: [sym] })}
    <div class="callout">${label(action)} <p>${esc(reason)}.</p></div>
    ${allocation}
    ${setup ? setupExplain(setup) : ""}
    <h3>Ranking details</h3>
    ${pairs([
      ["Volatility rank", row.rank ? `${row.rank} of ${d.ranks.filter((r) => r.rank).length}` : "Excluded"],
      ["126-session volatility", pct(row.vol)],
      ["63-session volatility", pct(row.recent)],
      ["Prior median daily turnover", compact(row.turnover)],
      ["Maximum starting weight", row.rank ? pct(row.cap) : "—"],
      ["Next monthly review", dt(d.review, "year")],
    ])}
    <p class="note">Daily ranks favor steadier stocks. Only qualifying month-end orders receive a paper Buy. Volatility is annualized. Charts include up to 60 sessions in comparable share units.</p>
    <button data-info="strategy" class="link">Full strategy rules ${icon("arrow", 15)}</button>`);
}
function trialDialog(index) {
  const r = allTrials[index];
  const results =
    r.growth == null
      ? ""
      : `<div class="metrics">
    ${box("Net return", delta(r.growth))}${box("Max drawdown", pct(r.drawdown))}
    ${box("Double costs", delta(r.stress))}${box(benchmark, delta(r.vti))}</div>
    ${r.curve ? graph(r.curve, { width: 480, height: 152, title: "Historical balances", seriesNames: ["Strategy", benchmark] }) + legend([["Strategy"], [benchmark]]) : ""}
    ${pairs([
      ["Closed trades", r.trades],
      ["Modeled costs", money(r.cost)],
      ...(!fake
        ? [
            ["Average exposure", pct(r.exposure)],
            ["Profitable years (separate starts)", r.years + " / 10"],
            ["Positive test periods", r.folds == null ? "—" : r.folds + " / 4"],
            ["Periods beating VTI", r.wins == null ? "—" : r.wins + " / 4"],
            ["Net across four periods", delta(r.validation)],
            ["Rolling 63-session win rate", pct(r.winRate, 1)],
            ["Lower bound · 20-day blocks", delta(r.lower20)],
            ["Lower bound · 40-day blocks", delta(r.lower40)],
          ]
        : []),
    ])}`;
  const annual =
    r.growth != null && r.annual
      ? `<h3>Separate calendar years</h3>
    <div class="years">${Object.entries(r.annual)
      .map(([y, v]) => `<div>${y}<b class="${tone(v)}">${delta(v, 1)}</b></div>`)
      .join("")}</div>
    <p class="note">Each year starts flat with $10,000. The continuous result above carries positions and any risk pause across years.</p>`
      : "";
  showDialog(`<div class="eyebrow purple">${esc(r.source)} · ${r.period}</div>
    <h2 id="dialog-title" class="dialog-name">${esc(r.name)}</h2>
    ${label(r.status)} ${r.key === state.lab.baseline ? label("Baseline") : ""}
    <p>${esc(r.hypothesis || "Original historical screen. Each result uses the same risk rules and trading cost assumptions.")}</p>
    ${results}${annual}
    ${r.earlier ? `<p>On the earlier 2010–2014 sample, ${r.earlier.years}/5 separate years had gains. Continuous return was ${delta(r.earlier.growth)} versus ${delta(r.earlier.vti)} for VTI.</p>` : ""}
    ${r.error ? `<p>${esc(r.error)}</p>` : ""}
    ${r.gaps?.length ? `<h3>Missing observations</h3><p>${r.gaps.map(esc).join("<br>")}</p>` : ""}
    ${r.reasons?.length ? `<h3>Checks missed</h3><p>${esc(r.reasons.join(" · "))}</p>` : ""}
    ${r.registered ? `<p class="note">Rule ${esc(r.key)} · Registration ${esc(r.registered.slice(0, 12))}${r.submitted ? " · " + r.submitted : ""}</p>` : ""}
    <button class="link" data-info="research">Read the method ${icon("arrow", 15)}</button>`);
}
function infoDialog(kind) {
  let title, body;
  if (kind === "strategy") {
    title = "Guarded low volatility";
    body = `<p>The daily list ranks stocks by their annualized volatility over 126 trading sessions, lowest first. A low rank alone does not trigger an order.</p>
    <h3>1. Check the market</h3><p>Require 253 valid sessions, a close of at least $5, $5M median turnover over the previous 20 sessions and a verified issuer and sector. ${benchmark} must close above its 200-session average at month-end.</p>
    <h3>2. Size the purchases</h3><p>Place up to five new orders. Limit an issuer to 10%, a sector to 25% and total exposure to 60%. Scale the 10% weight down by 12% divided by trailing 63-session volatility when above 12%. Cap participation at 0.1% of median turnover.</p>
    <h3>3. Simulate fills</h3><p>Buy whole shares at the next regular open with a 3% all-in ceiling. Every trade costs 0.10% per side. Cash settles the next trading day. At most ten positions can be open.</p>
    <h3>4. Manage exits</h3><p>Exit at the twentieth trading close or at the next available open after a 5% closing loss. At an 8% account drawdown, pause new entries and exit at the next open. Gaps can increase losses. A pause stays in force.</p>`;
  } else if (kind === "queue") {
    title = "Upcoming tests";
    body = state.lab.queue.map((r) => `<h3>${esc(r.name)}</h3><p>${esc(r.hypothesis)}</p>`).join("");
  } else if (kind === "research") {
    title = "How tests are scored";
    body = fake
      ? "<p>The same five rules run on simulated daily prices from October through December 2026. The demo compares two cost levels. There is too little history for a qualifying test.</p>"
      : `<p>Each new idea is registered before it runs. The lab uses historical S&amp;P 500 membership, a $10,000 starting account and simulated fills. Sectors and auction prices are approximations. The research screen excludes prices after 2024.</p>
    <h3>Consistency</h3><p>Require gains in at least eight of ten separately started years, positive 2015–2024 continuous growth at 0.10% and 0.20% per side, and no 8% drawdown pause.</p>
    <h3>Market comparisons</h3><p>Four 126-session comparisons follow 20-session gaps. Each starts flat and carries the risk pause forward. At least three must be profitable and at least three must beat VTI. Also require positive combined returns and outperformance at both costs, a drawdown below 8% and wins over VTI in at least 60% of rolling 63-session windows.</p>
    <h3>Uncertainty</h3><p>Resample paired daily results 10,000 times with 20- and 40-session blocks. Require the fifth percentile of relative returns to be positive at both lengths. Reusing history for many trials can produce misleading winners. Any passing result needs separate review and forward paper testing.</p>`;
  } else {
    title = "About TradeDesk";
    body = `<p>${fake ? "The interview demo uses invented companies and fictional daily prices." : "This is a private paper account. Data comes from " + esc(current().source) + "."} No brokerage is connected.</p>
    <h3>Reading signals</h3><p>Buy means a simulated order is queued. Hold and Sell describe current paper positions. Watch means a stock passes the screen without a new order. An excluded stock failed an eligibility check.</p>
    <h3>Daily routine</h3><p>Use the date picker to replay a close. Star companies to save them in this browser. Search by company, ticker or sector. Select a stock for its risk, trading costs and rationale.</p>
    <p>${state.token ? "The local service closes after 30 minutes without a request." : "This offline report is a snapshot. Run TradeDesk locally to publish a newer report."} The private book blocks new entries after 7 a.m. Eastern on the next trading day. All times refer to the New York market.</p>
    <button class="link" data-info="strategy">See the baseline ${icon("arrow", 16)}</button>`;
  }
  showDialog(
    `<div class="eyebrow purple">TradeDesk · ${modeTitle}</div><h2 class="dialog-name" id="dialog-title">${title}</h2>${body}`,
  );
}
