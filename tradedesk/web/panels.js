function portfolio() {
  const d = current(),
    data = days.slice(Math.max(0, idx - period + 1), idx + 1);
  const fees = d.costsToDate;
  const highWater = d.peak;
  const drawdown = d.drawdown;
  return `<div class="layout">
  <div class="stack">
  <article class="card padded">
    <div class="cardtop"><h2>Account value</h2>
    <div class="pills">${[
      [5, "1W"],
      [21, "1M"],
      [60, "3M"],
      [126, state.truncated ? "6M" : "All"],
    ]
      .map(([v, name]) => `<button data-period="${v}" aria-pressed="${period === v}">${name}</button>`)
      .join("")}</div></div>
    <div class="balance">${money(d.nav)}</div>
    <div class="daily ${tone(d.nav - 10000)}">${net(d.nav - 10000)} (${delta(d.nav / 10000 - 1)}) <span class="muted">since start</span></div>
    ${graph(
      data.map((row) => [row.date, row.nav, row.benchmark]),
      { height: 204, title: "Equity in USD", seriesNames: ["Paper", benchmark] },
    )}
    ${legend([
      ["Paper account", money(d.nav)],
      [benchmark, money(d.benchmark)],
    ])}
    <p class="note">${
      d.began
        ? `Both series start with $10,000 at the ${dt(d.began, "year")} close. The comparison reinvests distributions on the ex-date.`
        : "Waiting for the first timely close. Both balances stay at $10,000 during historical catch-up."
    }</p>
  </article>
  <article class="card"><div class="cardtop padrow"><h2>Holdings <span class="counter">${d.positions.length}</span></h2><a class="link" href="#activity">Activity ${icon("arrow", 15)}</a></div>
  ${
    d.positions.length
      ? `<div class="scroll"><table class="plain"><thead><tr><th>Stock</th><th>Shares</th><th>Value</th><th>Open P&amp;L</th><th>Exit</th></tr></thead>
  <tbody>${d.positions
    .map(
      (
        p,
      ) => `<tr data-stock="${esc(p.symbol)}"><td>${ticker(bySymbol(p.symbol))}</td><td>${p.qty}</td><td>${money(p.value)}</td>
    <td class="${tone(p.price - p.basis)}">${net(p.value - p.qty * p.basis)}</td><td>${exitLabel(p, d)}</td></tr>`,
    )
    .join("")}</tbody></table></div>`
      : empty(
          "All cash",
          "Paper buys require a timely month-end signal and an open below the price cap.",
          "cash",
        )
  }</article>
  ${
    d.orders.length
      ? `<article class="card padded"><h2>Orders for ${dt(d.next)}</h2>
    ${d.orders.map((o) => `<div class="pair">${ticker(bySymbol(o.symbol))}<b>${o.qty} shares · ${money(o.limit)} cap</b></div>`).join("")}</article>`
      : ""
  }
  </div><aside>
    <article class="card padded"><h2>Cash &amp; positions</h2>
    ${pairs([
      ["Available cash", money(d.cash)],
      ["Invested", money(d.held)],
      ["Unsettled sales", money(d.unsettled)],
      ["Dividend receivables", money(d.income)],
      ["Costs to date", money(fees)],
    ])}
    <p class="note">Sale proceeds settle next session. Receivables count toward value but cannot fund orders.</p>
    </article>
    <article class="card padded"><div class="cardtop"><h2>Risk limits</h2>${label(d.paused ? "Paused" : degraded(d) ? "Review" : "Active")}</div>
    ${meter("Exposure", d.held / d.nav, 0.6)}${meter("Largest position", Math.max(0, ...d.positions.map((p) => p.value / d.nav)), 0.1)}
    ${meter(
      "Largest sector",
      Math.max(
        0,
        ...Array.from(
          new Set(d.positions.map((p) => p.sector)),
          (s) => d.positions.filter((p) => p.sector === s).reduce((sum, p) => sum + p.value, 0) / d.nav,
        ),
      ),
      0.25,
    )}
    ${meter("Drawdown", drawdown, 0.08)}
    <p class="note">Peak value ${money(highWater)}. New orders respect the exposure limits. Prices can drift above them between reviews.</p>
    <button data-info="strategy" class="link">View rules ${icon("arrow", 15)}</button></article>
  </aside></div>`;
}
function meter(name, value, limit) {
  return `<div class="meter"><div class="split"><span>${name}</span><b>${pct(value, 1)} / ${pct(limit, 0)}</b></div>
    <div class="allocation"><div class="${value >= limit ? "warning" : ""}" style="width:${Math.min(100, (value / limit) * 100)}%"></div></div></div>`;
}
function pairs(rows) {
  return rows.map(([key, val]) => `<div class="pair"><span>${key}</span><b>${val}</b></div>`).join("");
}
function researchRows() {
  const choices = allTrials
    .map((r, i) => ({ ...r, originalIndex: i }))
    .filter((r) => {
      if (trialGroup === "incomplete") return ["Failed", "Incomplete", "Running"].includes(r.status);
      if (trialGroup === "new") return r.source === "Challenger" && scored(r);
      return scored(r);
    });
  return choices.sort((a, b) => {
    if (trialSort === "default") return (b.key === state.lab.baseline) - (a.key === state.lab.baseline);
    return (a[trialSort] - b[trialSort]) * (trialSort === "drawdown" ? 1 : -1);
  });
}
function forwardPanel() {
  const study = state.comparison,
    last = study.series.at(-1);
  const title = fake ? "Parallel replay" : "Forward paper comparison";
  const lead = last
    ? `${study.sessions} of ${study.limit} sessions · Through ${dt(last[0], "year")}`
    : "Awaiting a timely close";
  return `<article class="card padded forward-panel"><div class="cardtop"><h2>${title}</h2><span class="muted">${lead}</span></div>
    ${
      last
        ? `${graph(study.series, { width: 920, height: 120, title: "Research observation", seriesNames: ["Baseline", "Downside risk"] })}
    ${legend([
      ["Low volatility", money(last[1])],
      ["Downside risk", money(last[2])],
    ])}`
        : ""
    }
    <p class="note">${last ? "Both accounts use the same position caps and trading costs." : `From ${dt(study.eligible, "year")}, the first timely close starts a ${study.limit}-session comparison.`}
    The downside-risk rule runs in its own paper account. It cannot change the baseline or place real trades.</p></article>`;
}
function research() {
  const lab = state.lab,
    base = allTrials.find((t) => t.key === lab.baseline),
    trial = lab.queue[0];
  const wait = lab.runs.some((r) => r.status === "Running"),
    limited = lab.used >= lab.limit;
  const showRun = !fake && lab.available && state.token && trial;
  const tested = allTrials.filter(scored);
  const passing = tested.filter((r) => r.passed).length;
  const panel =
    base && scored(base)
      ? `<article class="card padded">
    <div class="cardtop"><div class="eyebrow purple">${icon("shield", 16)} Current baseline</div>
      <button class="link" data-trial="${allTrials.indexOf(base)}">Test details ${icon("arrow", 15)}</button></div>
    <h2 class="bigtitle">Guarded low volatility</h2>
    <div class="metrics">
    ${box("Net return", delta(base.growth), base.period)}${box(benchmark, delta(base.vti), "Same period")}
    ${box("Max drawdown", pct(base.drawdown), "Peak to trough")}${box("Double costs", delta(base.stress), "20 bps per side")}
    </div>
    ${base.curve ? graph(base.curve, { height: 155, title: "Historical equity comparison", seriesNames: ["Baseline", benchmark] }) : ""}
    ${legend([
      ["Low volatility", money(10000 * (1 + base.growth))],
      [benchmark, money(10000 * (1 + base.vti))],
    ])}
    <p class="note">${fake ? "Short fictional replay. Results have no predictive value." : `The baseline won ${base.wins} of 4 comparisons against VTI. The paper account uses it provisionally while research continues.`}</p>
  </article>`
      : "";
  const queue = fake
    ? `<article class="card padded"><h2>Fictional research</h2><p>All five rules use the same synthetic prices and portfolio limits. Compare their behavior at two cost levels.</p>
    <button class="link" data-info="research">Read the method ${icon("arrow", 15)}</button></article>`
    : `<article class="card padded">
    <div class="cardtop"><h2>Experiment queue</h2>${icon("flask", 20, "purple")}</div>
    <div class="mini-stats">${box("Scored", tested.length)}${box("Passed", passing)}${box("Queued", lab.remaining)}</div>
    ${trial ? `<div class="next-test"><div class="eyebrow">${lab.repair ? "Retry after data repair" : "Next test"}</div><h3>${esc(trial.name)}</h3><p>${esc(trial.hypothesis)}</p></div>` : lab.unverified ? "<p>Results hidden pending verification.</p>" : "<p>The registered queue is complete. All outcomes remain available.</p>"}
    ${showRun ? `<button class="btn primary full" data-api="next" ${wait || limited ? "disabled" : ""}>${icon("play", 16)}${limited ? "Daily limit reached" : wait ? "Test running" : "Run next test"}</button>` : ""}
    <p class="note">${!lab.available ? "Private research history unavailable." : !state.token ? "Saved report. Open the local app to run a test." : `${lab.used} of ${lab.limit} attempts used today. One active trial at a time.`}</p>
    ${trial ? `<button class="link" data-info="queue">See all proposals ${icon("arrow", 15)}</button>` : ""}
    </article>`;
  const filtered = researchRows();
  const controls = `<div class="table-controls">
    ${
      fake
        ? ""
        : `<select class="choice" id="group" aria-label="Which experiments">${[
            ["tested", "All scored"],
            ["new", "Challengers"],
            ["incomplete", "Other attempts"],
          ]
            .map(([k, n]) => `<option value="${k}" ${k === trialGroup ? "selected" : ""}>${n}</option>`)
            .join("")}</select>`
    }
    <select id="trial-sort" class="choice" aria-label="Sort strategies">${[
      ["default", "Baseline first"],
      ["growth", "Highest return"],
      ["drawdown", "Lowest drawdown"],
      ["stress", "Best under stress"],
    ]
      .map(([k, n]) => `<option value="${k}" ${k === trialSort ? "selected" : ""}>${n}</option>`)
      .join("")}</select>
    </div>`;
  return `<div class="layout lab"><div class="stack">${panel}</div><aside>${queue}
    ${
      fake
        ? ""
        : `<article class="card sidecard"><h2>Evaluation rules</h2><p>Four 126-session windows, two cost levels and a market comparison. No automatic promotion.</p>
    <button data-info="research" class="link">Read the method ${icon("arrow", 15)}</button></article>`
    }</aside></div>
    ${forwardPanel()}<article class="card lab-table"><div class="cardtop padrow"><h2>Strategy results <span class="counter">${filtered.length}</span></h2>${controls}</div>
    ${
      filtered.length
        ? `<div class="scroll"><table class="plain"><thead><tr><th>Strategy</th><th>Net return</th><th>Max drawdown</th><th>Double costs</th><th>Closed trades</th>${fake ? "" : "<th>Wins vs VTI</th>"}<th>Result</th></tr></thead>
    <tbody>${filtered
      .map(
        (r) => `<tr data-trial="${r.originalIndex}">
      <td><button data-trial="${r.originalIndex}" class="tablelink">${esc(r.name)} ${r.key === lab.baseline ? label("Baseline") : ""}</button></td>
      <td class="${tone(r.growth)}">${delta(r.growth)}</td><td>${r.growth == null ? "—" : pct(r.drawdown)}</td>
      <td>${delta(r.stress)}</td><td>${r.growth == null ? "—" : r.trades}</td>${fake ? "" : `<td>${r.wins == null ? "—" : r.wins + "/4"}</td>`}<td>${label(r.status)}</td></tr>`,
      )
      .join("")}</tbody></table></div>`
        : empty("No matching attempts", "Results will appear here after a registered run.", "flask")
    }</article>`;
}
