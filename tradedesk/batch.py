"""Single-run paper briefing. No scheduler, broker, model or notification credentials."""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import book, comparison, feeds, research, supplement
from .calendar import NY, latest_close, published_in_time
from .market import demo
from .store import Store, encode


@dataclass(frozen=True)
class Options:
    mode: str
    root: Path
    output: Path
    csv: Path | None = None
    massive: bool = False

    @property
    def fixed(self):
        return any((self.root / "daily").glob("*.json"))


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as f:
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            Path(f.name).unlink(missing_ok=True)
            raise
    try:
        Path(f.name).replace(path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def current(cfg):
    pointer = cfg.root / "current"
    name = pointer.read_text().strip() if pointer.exists() else "incoming"
    path = (cfg.root / name).resolve()
    if not path.is_relative_to(cfg.root.resolve()) or not (path / "receipt.json").exists():
        raise ValueError("No verified private inputs. Use batch --refresh, --csv or --demo")
    return path


def snapshot(cfg, now=None, *, store=None):
    store = store or Store(cfg.root)
    report = book.view(store, cfg.mode, now)
    notes = []
    if cfg.mode == "demo":
        from replay.verify_demo import verify_demo

        lab = research.simulated()
        report["proof"] = verify_demo()
    else:
        try:
            lab = research.overview(store, now)
        except Exception:
            try:
                lab = research.overview(store, now, include_prior=False)
                notes.append("The original research comparison failed verification and is hidden.")
            except Exception:
                lab = research.unavailable()
                notes.append("Research results could not be verified. They are hidden until repaired.")
    return report | {"lab": lab, "comparison": comparison.view(store, cfg.mode), "warnings": notes}


class _ClockChanged(Exception):
    pass


def republish(cfg, notes=(), now=None):
    """Serialize follow-up exports with the writer of the next market session."""
    with Store(cfg.root).publication() as draft:
        report = snapshot(cfg, now, store=draft)
        report["warnings"] = list(dict.fromkeys([*notes, *report["warnings"]]))
        publish(cfg, report)
    return report


def _publish_day(cfg, store, market, now, source, path):
    with store.publication() as draft:
        started = now or datetime.now(NY)
        if cfg.mode == "paper" and not cfg.csv:
            market = feeds.keep_first_volumes(draft, market)
        book.build(draft, market, now=started)
        with draft.transaction() as db:
            db.execute(
                "DELETE FROM data_holds WHERE mode=? AND (source=? OR ?='refresh')",
                (cfg.mode, source, source),
            )
        notes = []
        try:
            comparison.record(draft, market, started)
        except Exception as exc:
            notes.append(f"The comparison is on hold. {exc}")
        report = snapshot(cfg, started, store=draft)
        report["warnings"].extend(notes)
        publish(cfg, report)
        if path:
            atomic(cfg.root / "current", str(path.relative_to(cfg.root)))
        if cfg.mode != "demo":
            finished = now or datetime.now(NY)
            d = market.dates[-1]
            if latest_close(started) != latest_close(finished) or (
                published_in_time(d, started) and not published_in_time(d, finished)
            ):
                raise _ClockChanged()
    return report


def _hold_last(cfg, store, source, now):
    with store.transaction() as db:
        if not db.execute("SELECT 1 FROM days WHERE mode=?", (cfg.mode,)).fetchone():
            return
        reason = "Market update failed. The last verified book is read-only pending a successful update."
        db.execute(
            """INSERT INTO data_holds VALUES(?,?,?) ON CONFLICT(mode) DO UPDATE
                      SET reason=excluded.reason, source=CASE WHEN data_holds.source='refresh'
                          THEN 'refresh' ELSE excluded.source END""",
            (cfg.mode, reason, source),
        )
    # Keep the hold in SQLite even if the output disk is unavailable.
    republish(cfg, now=now)


def daily(cfg, *, refresh=False, trials=0, now=None, retry=None):
    """New private sessions only receive entry orders before their actual deadline."""
    if not 0 <= trials <= 3:
        raise ValueError("Run zero to three research jobs at a time")
    if cfg.mode == "demo" and (refresh or cfg.csv or retry or cfg.massive):
        raise ValueError("Demo mode cannot use private data")
    if refresh and (cfg.massive or cfg.fixed):
        raise ValueError("A fixed universe cannot switch price sources. Keep the original seed")
    if refresh and cfg.csv:
        raise ValueError("Choose one price source")
    store = Store(cfg.root)
    source = "refresh" if refresh else "massive" if cfg.massive else "local"
    path = None
    try:
        if cfg.mode == "demo":
            market = demo()
        elif cfg.csv:
            market = feeds.csv_market(cfg.csv)
        else:
            path = feeds.refresh(cfg.root) if refresh else current(cfg)
            market = feeds.archive(path)
        if cfg.mode == "paper" and (cfg.massive or cfg.fixed):
            market = supplement.extend(market, cfg.root / "daily", now or datetime.now(NY), cfg.massive)
        try:
            report = _publish_day(cfg, store, market, now, source, path if refresh else None)
        except _ClockChanged:
            # The first draft was rolled back. Re-score against the actual cutoff.
            report = _publish_day(cfg, store, market, now, source, path if refresh else None)
    except Exception as exc:
        if cfg.mode == "paper":
            try:
                _hold_last(cfg, store, source, now)
            except Exception as failure:
                exc.add_note(f"Unable to republish the prior report. {failure}")
        raise
    if cfg.mode != "demo" and (trials or retry):
        # Research starts only after delivery and cannot undo the paper ledger.
        notes = report["warnings"] + research_batch(cfg, trials, retry=retry, now=now)
        report = republish(cfg, notes, now)
    return report


def research_batch(cfg, trials, *, retry=None, now=None):
    if cfg.mode != "paper" or not 0 <= trials <= 3:
        raise ValueError("Invalid research configuration")
    store = Store(cfg.root)
    warnings = []
    if trials or retry:
        try:
            status = research.overview(store, now, include_prior=False)
        except Exception:
            return ["Research results could not be verified. They are hidden until repaired."]
        if not status["available"]:
            warnings.append("The frozen history is unavailable. Research is on hold.")
        else:
            for i in range(1 if retry else trials):
                today = (now or datetime.now(NY)).astimezone(NY).date()
                key = "retry/" + retry if retry else f"batch/{today}/{i}"
                try:
                    research.run_one(store, key, now, retry=retry)
                except Exception as exc:
                    warnings.append(f"The research trial failed. {exc}")
                    break
    return warnings


def note(report):
    """A short, dated text that a private delivery client can consume."""
    day = report["days"][-1]
    fake = report["mode"] == "demo"
    heading = "Fictional demo" if fake else "Paper only"
    lines = [f"TradeDesk · {heading} · {day['date']} close"]
    blocked = report["stale"] or day["missing"] or report.get("hold")
    if report["stale"]:
        lines.append(f"Delayed · Expected {report['expected']}. Historical watchlist only.")
    elif blocked:
        lines.append("Market data on hold. Check the last verified report.")
    elif day["paused"]:
        lines.append(f"Risk pause since {day['paused']}. No new positions.")
    elif day["orders"]:
        lines.append(
            f"Paper Buy · {', '.join(o['symbol'] for o in day['orders'])} · {day['next']} open, subject to caps."
        )
    elif not day["timely"]:
        lines.append("Entry cutoff missed. Watchlist only.")
    elif not day["trend"]:
        lines.append("No new entries. The market closed at or below its 200-day average.")
    else:
        lines.append(f"No new entries. Month-end review {day['review']}.")
    lines.append(
        f"Account ${day['nav']:,.2f} · {len(day['positions'])} holdings · {day['drawdown']:.2%} below peak"
    )
    exits = [p["symbol"] for p in day["positions"] if p["exiting"] or p["due"] == day["next"]]
    if exits:
        lines.append("Exit alert · " + ", ".join(exits))
    ranked = [r["symbol"] for r in day["ranks"] if r["eligible"]]
    if ranked:
        lines.append(f"Watchlist · {', '.join(ranked[:5])} · {len(ranked)} ranked")
    if not fake:
        results = report["lab"]["runs"]
        if report["lab"].get("unverified"):
            lines.append("Research on hold pending verification.")
        elif results:
            lines.append(f"Last test · {results[0]['name']} · {results[0]['status']}")
    return "\n".join(lines) + "\n"


def briefing(report):
    d = report["days"][-1]
    lab = report["lab"]
    fake = report["mode"] == "demo"
    stale = report["stale"]
    degraded = stale or d["missing"] or report.get("hold")
    heading = "Fictional demo" if fake else "Paper only"
    benchmark = "Demo market" if fake else "VTI"
    relation = "above" if d["trend"] else "at or below"
    quiet = [r for r in d["ranks"] if r["eligible"]]
    lines = [f"# TradeDesk morning brief · {d['date']}", "", f"**{heading}** · {d['source']}", ""]
    if stale:
        lines += [f"**Stale data** · Expected {report['expected']}. Historical watchlist only.", ""]
    if report.get("hold"):
        lines += [f"**Update on hold** · {report['hold']}", ""]
    if d["missing"]:
        lines += [f"{d['missing']} quotes missing. No new entries.", ""]
    lines += [
        f"{benchmark} closed at {d['market']:.2f}, {relation} its 200-session average of {d['avg']:.2f}.",
        f"Guarded low volatility · {len(quiet)} eligible · Month-end review {d['review']}.",
        f"Account \u0024{d['nav']:,.2f} · Available cash \u0024{d['cash']:,.2f} · {len(d['positions'])} holdings.",
        "",
    ]
    if d["paused"]:
        lines += [f"Risk pause since {d['paused']}. New entries are blocked.", ""]
    if d["orders"] and not degraded:
        lines += [f"## Simulated orders for {d['next']}", ""]
        lines += [
            f"- {o['symbol']} · {o['qty']} shares · all-in cap \u0024{o['limit']:.2f}"
            for o in d["orders"]
        ]
    else:
        lines += ["No new paper entries."]
    lines += [
        "",
        "## Stocks to review",
        "",
        "| Rank | Stock | Close | 126-day volatility | Paper signal |",
        "| ---: | --- | ---: | ---: | --- |",
    ]
    for r in quiet[:20]:
        action = "Review" if degraded and r["action"] in ("Buy", "Hold", "Sell") else r["action"]
        lines.append(
            f"| {r['rank']} | {r['symbol']} | \u0024{r['price']:.2f} | {r['vol']:.1%} | {action} |"
        )
    if d["positions"]:
        lines += ["", "## Paper holdings", ""]
        for p in d["positions"]:
            exiting = p["exiting"] or p["due"] == d["next"]
            action = "Review" if degraded else ("Sell" if exiting else "Hold")
            lines.append(
                f"- {p['symbol']} · {action} · {p['qty']:g} shares · scheduled close {p['due']}"
                + (" · Exit alert recorded" if exiting else "")
            )
    if d["watch"]["items"]:
        lines += ["", "## Short-term watchlist · research only", ""]
        for item in d["watch"]["items"]:
            lines.append(
                f"- {item['symbol']} · {item['kind']} · {item['state']} · "
                f"{item['horizon']} sessions · level ${item['level']:.2f}"
            )
    lines += ["", "## Research", ""]
    if lab["runs"]:
        r = lab["runs"][0]
        lines += [f"{r['name']} · {r['status']} · {r['period']}."]
    if not fake and not lab.get("unverified"):
        lines += [f"{lab['remaining']} proposals remain. No automatic strategy changes."]
    lines += [
        "",
        *report.get("warnings", []),
        "Research and simulated fills only. Decisions expire after the stated session.",
        "",
    ]
    return "\n".join(lines)


def publish(cfg, report):
    from .views import document

    existing = cfg.output / "summary.json"
    if cfg.mode != report["mode"] or (
        existing.exists() and json.loads(existing.read_text())["mode"] != cfg.mode
    ):
        raise ValueError("Use separate output directories for private and demo reports")
    text = briefing(report)
    html = document(report)
    day = report["days"][-1]
    files = {
        f"briefs/{day['date']}.md": text,
        "morning.md": text,
        "morning.txt": note(report),
        "summary.json": encode({k: v for k, v in report.items() if k != "days"} | {"latest": day}),
        "index.html": html,
    }
    if cfg.mode == "demo":
        files["TradeDesk-Interview.html"] = html
    _deliver(cfg.output, files)


def _deliver(output, files):
    """Flush every artifact before exposing any, and restore on a failed rename."""
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        for name, content in files.items():
            atomic(stage / name, content)
        changed = []
        try:
            for name in files:
                target = output / name
                target.parent.mkdir(exist_ok=True)
                previous = None
                if target.exists():
                    previous = stage / ("previous-" + target.name)
                    os.link(target, previous)
                (stage / name).replace(target)
                changed.append((target, previous))
        except BaseException:
            for target, previous in reversed(changed):
                if previous is None:
                    target.unlink(missing_ok=True)
                else:
                    previous.replace(target)
            raise
