let toastTimeout;
function toast(message, permanent = false) {
  const box = $("#notice");
  box.textContent = message;
  box.classList.add("visible");
  clearTimeout(toastTimeout);
  if (!permanent) toastTimeout = setTimeout(() => box.classList.remove("visible"), 3200);
}
function render() {
  maskExpired();
  section = Object.hasOwn(sections, location.hash.slice(1)) ? location.hash.slice(1) : "brief";
  document.title = sections[section][0] + " · TradeDesk";
  $("#nav").innerHTML = Object.entries(sections)
    .map(
      ([slug, [title, glyph]]) =>
        `<a href="#${slug}" ${section === slug ? 'aria-current="page"' : ""}>${icon(glyph, 18)}${title}</a>`,
    )
    .join("");
  $("#about").innerHTML = icon("question", 20);
  $("#account-badge").innerHTML = icon("shield", 15) + modeTitle;
  $("#foot").innerHTML =
    `<span>${esc(current().source)}</span><span>${fake ? "Fictional research only" : "Simulated trades only"} · ${state.token ? "Local session" : "Saved report"}</span>`;
  $("#main").innerHTML =
    mainHeader() + banner() + { brief: morning, portfolio, research, activity }[section]();
  if (section === "brief") stocks();
}
function selectDay(i, focus = "#session") {
  idx = Math.max(0, Math.min(i, latest));
  count = 20;
  render();
  ($(focus + ":not(:disabled)") || $("#session"))?.focus({ preventScroll: true });
}
function jump(i) {
  idx = i;
  filter = "all";
  query = "";
  count = 20;
  if (section === "brief") render();
  else location.hash = "brief";
  window.scrollTo(0, 0);
}
function saveSymbol(symbol) {
  const was = starred.has(symbol);
  if (was) starred.delete(symbol);
  else starred.add(symbol);
  try {
    localStorage.setItem(storageName, JSON.stringify([...starred]));
    toast(symbol + (was ? " removed from saved stocks" : " saved"));
  } catch {
    toast("Saved for this visit only. Browser storage is unavailable.");
  }
  if (section === "brief") stocks();
  if (dialog.open) $(".star", dialog).outerHTML = star(symbol);
  const replacement = $(`[data-star="${CSS.escape(symbol)}"]`, dialog.open ? dialog : $("#main"));
  (replacement || $("#stock-filters [aria-pressed=true]"))?.focus({ preventScroll: true });
}
function exportSection(target) {
  maskExpired();
  const d = current(),
    rows = [],
    isBrief = target === "brief";
  if (isBrief) {
    let text = `# TradeDesk · Morning brief · ${d.date}\n\n${modeTitle} · ${d.source}\n\n`;
    if (degraded(d) || idx !== latest) text += "Historical snapshot. No new orders from this export.\n\n";
    if (state.hold) text += state.hold + "\n\n";
    text += `Guarded low volatility · ${benchmark} ${money(d.market)} · 200-session average ${money(d.avg)}\n\n`;
    text += `Paper balance ${money(d.nav)} · ${d.positions.length} holdings · Month-end review ${d.review}\n\n`;
    text +=
      "| Rank | Symbol | Close | Daily change | Annual volatility | Paper signal |\n|---:|---|---:|---:|---:|---|\n";
    for (const r of d.ranks.filter(
      (r) => r.rank && (r.rank <= 20 || starred.has(r.symbol) || ["Buy", "Hold", "Sell"].includes(r.action)),
    )) {
      text += `| ${r.rank} | ${r.symbol} | ${money(r.price)} | ${delta(r.change)} | ${pct(r.vol, 1)} | ${status(r)} |\n`;
    }
    if (d.positions.length) {
      text += "\n## Paper holdings\n\n";
      for (const p of d.positions)
        text += `- ${p.symbol} · ${p.qty} shares · ${status(bySymbol(p.symbol))} · ${exitLabel(p, d)}\n`;
    }
    if (d.watch.items.length) {
      text += "\n## Short-term watchlist · research only\n\n";
      for (const w of d.watch.items)
        text += `- ${w.symbol} · ${w.kind} · ${w.state} · ${w.horizon} sessions · ${money(w.level)}\n`;
    }
    text += "\nResearch only. No real orders.\n";
    return download(state.mode + "-" + target + "-" + d.date + ".md", text, "text/markdown");
  }
  if (target === "portfolio") {
    rows.push([
      "date",
      "paper_equity",
      "cash",
      "held",
      "unsettled",
      "receivable",
      "costs",
      "drawdown",
      "market_value",
    ]);
    for (const a of days.slice(0, idx + 1))
      rows.push([a.date, a.nav, a.cash, a.held, a.unsettled, a.income, a.costs, a.drawdown, a.benchmark]);
  } else if (target === "research") {
    rows.push([
      "strategy",
      "period",
      "net_return",
      "market_return",
      "double_cost_return",
      "drawdown",
      "status",
      "checks_missed",
      "registration",
    ]);
    for (const r of researchRows())
      rows.push([
        r.name,
        r.period,
        r.growth,
        r.vti,
        r.stress,
        r.growth == null ? null : r.drawdown,
        r.status,
        (r.reasons || []).join(" / "),
        r.registered,
      ]);
  } else {
    rows.push(["date", "kind", "event", "stock", "description", "amount"]);
    for (const r of logRows()) rows.push([r.date, r.kind, r.title, r.symbol, r.description, r.amount]);
  }
  const quote = (x) => {
    let s = String(x ?? "");
    if (typeof x === "string" && /^\s*[=+\-@]/.test(s)) s = "'" + s;
    return '"' + s.replaceAll('"', '""') + '"';
  };
  download(
    state.mode + "-" + target + "-" + (target === "research" ? days[latest].date : d.date) + ".csv",
    rows.map((r, i) => [i ? state.mode : "mode", ...r].map(quote).join(",")).join("\r\n"),
    "text/csv",
  );
}
function download(filename, text, type) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: type + ";charset=utf-8" }));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 3000);
}
async function job(button) {
  if (busy || !state.token) return;
  busy = true;
  const action = button.dataset.api,
    before = button.innerHTML;
  button.disabled = true;
  button.innerHTML = icon("refresh", 17, "spin") + " Working…";
  toast(
    action === "next"
      ? "Testing the next registered strategy…"
      : "Checking the public archive. A new file may take a minute…",
    true,
  );
  try {
    const res = await fetch("/api/" + action, { method: "POST", headers: { "X-TradeDesk": state.token } });
    const reply = await res.json();
    if (!res.ok) throw new Error(reply.error || "Unable to run this job.");
    try {
      sessionStorage.setItem(
        "desk-result",
        action === "next"
          ? "Experiment complete. Results updated."
          : reply.date === days[latest].date
            ? "No newer close from this source."
            : "Prices updated through " + reply.date,
      );
    } catch {}
    location.reload();
  } catch (err) {
    toast(
      err instanceof TypeError
        ? "The local service is unavailable. Reopen TradeDesk to reconnect."
        : err.message,
    );
    busy = false;
    button.disabled = false;
    button.innerHTML = before;
    if (action === "refresh") {
      state.hold = "Market update failed. Review the last verified book until the next successful refresh.";
      render();
    }
  }
}
function click(e) {
  if (e.target === dialog) {
    const bounds = dialog.getBoundingClientRect();
    if (
      e.clientX < bounds.left ||
      e.clientX > bounds.right ||
      e.clientY < bounds.top ||
      e.clientY > bounds.bottom
    )
      dialog.close();
    return;
  }
  const el = e.target.closest("button, tr[data-stock], tr[data-trial]");
  if (!el || el.disabled) return;
  const d = el.dataset;
  if (el.id === "about") return infoDialog("about");
  if ("proof" in d) return proofDialog(+d.proof);
  if ("dismiss" in d) return dialog.close();
  if ("star" in d) return saveSymbol(d.star);
  if ("stock" in d) return stockDialog(d.stock);
  if ("trial" in d) return trialDialog(+d.trial);
  if ("info" in d) return infoDialog(d.info);
  if ("export" in d) return exportSection(d.export);
  if ("step" in d) return selectDay(idx + Number(d.step), `[data-step="${d.step}"]`);
  if ("jump" in d) return jump(+d.jump);
  if ("latest" in d) return selectDay(latest);
  if ("filter" in d) {
    filter = d.filter;
    count = 20;
    stocks();
    $("#stock-filters [aria-pressed=true]").focus({ preventScroll: true });
  }
  if ("sort" in d) {
    asc = order === d.sort ? !asc : !["change", "price"].includes(d.sort);
    order = d.sort;
    stocks();
    $(`[data-sort="${d.sort}"]`).focus({ preventScroll: true });
  }
  if ("more" in d) {
    const start = count;
    count += 30;
    stocks();
    $$(".stocks tbody .ticker")[start]?.focus({ preventScroll: true });
  }
  if ("period" in d) {
    period = +d.period;
    render();
    $("[data-period][aria-pressed=true]")?.focus({ preventScroll: true });
  }
  if ("api" in d) job(el);
}
document.addEventListener("click", click);
$(".skip").addEventListener("click", (e) => {
  e.preventDefault();
  $("#main").focus();
});
document.addEventListener("input", (e) => {
  if (e.target.id === "search") {
    query = e.target.value;
    count = 20;
    stocks();
  }
});
document.addEventListener("change", (e) => {
  if (e.target.id === "session") return selectDay(+e.target.value);
  if (e.target.id === "activity-type") activityType = e.target.value;
  else if (e.target.id === "group") trialGroup = e.target.value;
  else if (e.target.id === "trial-sort") trialSort = e.target.value;
  else return;
  render();
  $("#" + e.target.id)?.focus({ preventScroll: true });
});
document.addEventListener("pointermove", (e) => {
  const el = e.target.closest(".plot");
  if (el) {
    const box = el.getBoundingClientRect(),
      total = JSON.parse(el.dataset.chart).data.length;
    inspectChart(el, Math.round(((e.clientX - box.left) / box.width) * (total - 1)));
  }
});
document.addEventListener("pointerout", (e) => {
  const el = e.target.closest(".plot");
  if (el && !el.contains(e.relatedTarget)) clearChart(el);
});
document.addEventListener("focusout", (e) => clearChart(e.target.closest(".plot")));
document.addEventListener("keydown", (e) => {
  const el = e.target.closest(".plot");
  if (el && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
    e.preventDefault();
    inspectChart(el, Number(el.dataset.point ?? -1) + (e.key === "ArrowRight" ? 1 : -1));
  } else if (e.key === "/" && !dialog.open && !e.target.matches("input,select") && $("#search")) {
    e.preventDefault();
    $("#search").focus();
  }
});
window.addEventListener("hashchange", () => {
  render();
  window.scrollTo(0, 0);
});
function expireReport() {
  if (!maskExpired()) return;
  if (dialog.open) dialog.close();
  render();
}
if (!fake) {
  window.addEventListener("pageshow", expireReport);
  window.addEventListener("focus", expireReport);
  document.addEventListener("visibilitychange", expireReport);
  if (!stale()) setTimeout(expireReport, expires - Date.now() + 1);
}
render();
try {
  const message = sessionStorage.getItem("desk-result");
  if (message) {
    toast(message);
    sessionStorage.removeItem("desk-result");
  }
} catch {}
