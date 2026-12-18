function setupTable(found) {
  const { items, counts } = current().watch;
  const list = items.filter((w) => found.has(w.symbol));
  const text = `<div class="screen-note"><b>${counts.scanned || 0} screened · ${counts.BreakoutTriggered || 0} breakouts · ${counts.PullbackTriggered || 0} pullbacks</b>
    <p>Research only. This list alternates between two screens, skips held and queued issuers and stops at 20. Near misses follow triggers within each screen.</p></div>`;
  const table = `<table class="ideas"><thead><tr>
    <th class="pin" aria-label="Save"></th><th class="left">Stock</th><th>Screen</th><th class="setup-price">Price</th><th>Level</th><th class="setup-state">Status</th>
  </tr></thead><tbody>
  ${list
    .map((w) => {
      const r = bySymbol(w.symbol);
      return `<tr data-stock="${esc(w.symbol)}"><td class="pin">${star(w.symbol)}</td><td class="name left">${ticker(r)}</td>
      <td>${w.kind}<small>${w.horizon} sessions</small></td>
      <td class="setup-price">${money(r.price)}</td><td>${money(w.level)}<small class="setup-only">${w.state}</small></td>
      <td class="setup-state">${label(w.state)}</td></tr>`;
    })
    .join("")}
  </tbody></table><div class="tablefoot">${list.length} names · Select a stock to see its trigger and risk</div>`;
  $("#rank-table").innerHTML =
    text +
    (list.length
      ? table
      : empty(
          query ? "No matching setups" : "No setups at this close",
          "The research list cannot place orders.",
        ));
}
function setupExplain(w) {
  const isBreakout = w.kind === "Breakout";
  const rule = isBreakout
    ? `The close must exceed the prior 20-session high of ${money(w.level)}. Within 2% below that high counts as near. A breakout can quickly reverse.`
    : `The stock must close above its prior 50-session average of ${money(w.mean)} and at least 3% below its prior 10-session high of ${money(w.reference)}. A 1% to 3% dip is near. The trend could break down.`;
  return `<div class="setup-detail"><h3>${w.kind} · ${w.horizon} sessions ${label(w.state)}</h3>
    ${pairs([
      ["Research level", money(w.level)],
      [isBreakout ? "Change from high" : "Dip from high", isBreakout ? delta(w.distance) : pct(w.distance)],
    ])}
    <p>${rule}</p><p class="note">Separate research observation. No order or forecast.</p></div>`;
}
function proofDialog(step) {
  if (!fake) return;
  const p = state.proof,
    a = p.a,
    b = p.b;
  const amounts = (title, select) =>
    `<div class="proof-row"><span>${title}</span><strong>${select(a)}</strong><strong>${select(b)}</strong></div>`;
  const triple = (x) => "$" + x.toFixed(3);
  const pages = [
    `<h2 id="dialog-title" class="dialog-name">One decision, two possible opens</h2>
    <p>This isolated replay gives the real paper engine a single fictional stock at the ${dt(p.signal, "year")} close. We will change just one input tomorrow.</p>
    <div class="callout"><div class="cardtop"><h3>${p.symbol} · ${money(p.close)}</h3>${label("Buy")}</div>
    ${pairs([
      ["Starting cash", money(10000)],
      ["Per-stock budget", money(1000)],
      ["All-in price ceiling", money(p.limit)],
      ["Whole shares", p.shares],
      ["Reserved amount", money(p.limit * p.shares)],
    ])}</div>
    <p>Both paths reserve ${p.shares} shares before the opening price is known. They use the same ${p.holding} closing prices and pay 0.10% per side.</p>
    <p class="note">Decision fingerprint</p><code>${a.sealed}</code>`,
    `<h2 id="dialog-title" class="dialog-name">Same closes, opposite returns</h2>
    <p>The opening price changes the cost of getting into the trade. Both paths have the same $102 closing exit after 20 sessions.</p>
    <div class="proof-box">
    <div class="proof-row"><span></span><strong>Path A</strong><strong>Path B</strong></div>
    ${amounts("Opening auction", (x) => money(x.opening))}
    ${amounts("Entry with cost", (x) => triple(x.entry))}
    ${amounts("Exit after cost", (x) => triple(x.exit))}
    ${amounts("Net on 9 shares", (x) => `<b class="${tone(x.pnl)}">${sign(x.pnl)}${triple(Math.abs(x.pnl))}</b>`)}
    </div>
    <div class="callout"><b>${a.sealed === b.sealed ? "Identical decisions verified" : "Fingerprint mismatch"}</b>
    <p>A backtest that bought at the previous close would have missed the loss in Path A.</p></div>`,
    `<h2 id="dialog-title" class="dialog-name">What if the worker crashes?</h2>
    <p>The verifier interrupts the worker after it saves the entry, before it acknowledges success. It then opens the database again and retries the same day.</p>
    <div class="proof-box">
    <div class="proof-row"><span></span><strong>Path A</strong><strong>Path B</strong></div>
    ${amounts("Cash after fill", (x) => money(x.cash))}
    ${amounts("Cash after retry", (x) => money(x.retried))}
    ${amounts("Entry fills", (x) => x.entryCount)}
    </div>
    <div class="callout"><strong>${icon("check", 17, "up")} One fill per path</strong>
    <p>${esc(a.eventId)}<br>${p.staleBlocked ? "The late-snapshot check also blocked both entries." : ""}</p></div>
    <p class="note">These are recorded test results. Reproduce the fault locally with</p>
    <code>python -m replay.verify_demo</code>`,
  ];
  showDialog(`<div class="eyebrow purple">Execution replay · ${step + 1} of 3</div>${pages[step]}
    <div class="cardtop proof-actions">${step ? `<button class="btn light" data-proof="${step - 1}">Back</button>` : ""}
    ${step === 2 ? '<button class="btn primary" data-dismiss>Done</button>' : `<button class="btn primary" data-proof="${step + 1}">${step ? "Inspect retry" : "Reveal fills"} ${icon("arrow", 16)}</button>`}</div>`);
}
