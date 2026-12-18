"""Run the frozen ten-rule batch with python -m replay.swing_screen."""

import argparse
import csv
import hashlib
import json
import os
import platform
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import numpy as np

from .swing import PARENTS, POLICIES, SEED_CASH, drawdown_limit_hit, passive, simulate
from .swing_data import DIGESTS, prepare
from .swing_monthly import Monthly

ROOT = Path("reports/swing-01")
SEED = 20261218
COSTS = (10, 20)
FIELDS = ("date", "signal_date", "symbol", "side", "shares", "raw_price", "cost", "ceiling")


def intervals(dates, earlier=False):
    years = {}
    for year in (range(2010, 2015) if earlier else range(2015, 2025)):
        rows = [i for i, d in enumerate(dates) if d.year == year]
        years[str(year)] = (rows[0], rows[-1]+1)
    if earlier:
        return {"earlier": (years["2010"][0], years["2014"][1]), **years}
    end = years["2024"][1]
    start = end - 4 * (126 + 20)
    if start < 504 + 60:
        raise ValueError("Insufficient warmup and development history")
    folds = {f"F{i+1}": (start + 146*i + 20, start + 146*(i+1)) for i in range(4)}
    return {"decade": (years["2015"][0], end), **years, **folds}


def lower_bounds(relative_logs):
    """Preserve daily benchmark pairing and each fold's own serial dependence."""
    result = {}
    for length in (20, 40):
        rng = np.random.default_rng(SEED)
        paths = np.zeros(10_000)
        for daily in relative_logs:
            n = len(daily)
            nblocks, tail = divmod(n, length)
            prefix = np.r_[0., np.cumsum(daily)]
            starts = rng.integers(0, n - length + 1, (len(paths), nblocks + bool(tail)))
            ends = starts + length
            if tail:
                ends[:, -1] -= length - tail
            paths += np.sum(prefix[ends] - prefix[starts], axis=1)
        result[f"lower_{length}"] = np.expm1(np.quantile(paths, .05))
    return result


def statistics(rows):
    strategy, vt, relative, wins = [], [], [], []
    for nav, vti in rows:
        x, y = np.diff(np.log(nav)), np.diff(np.log(vti))
        strategy.extend(x)
        vt.extend(y)
        relative.append(x-y)
        windows = np.log(nav / vti)
        wins.extend(windows[63:] > windows[:-63])
    curve = np.exp(np.r_[0., np.cumsum(strategy)])
    return {
        "return": np.expm1(sum(strategy)), "vti": np.expm1(sum(vt)),
        "relative": np.expm1(sum(strategy)-sum(vt)),
        "drawdown": np.max(1 - curve / np.maximum.accumulate(curve)),
        "positive_folds": sum(int(nav[-1] > nav[0]) for nav, _ in rows),
        "fold_wins": sum(int(nav[-1] > bench[-1]) for nav, bench in rows),
        "windows": len(wins), "window_wins": sum(map(int, wins)),
        "win_rate": np.mean(wins), **lower_bounds(relative),
    }


def summarize(policy, paths, baseline, windows, cost):
    summary, folds = [], []
    totals = Counter()
    for key, path in paths.items():
        i, j = windows[key]
        complete = not path.error and len(path.daily) == j - i
        navs, vti = path.navs, baseline[key]
        if complete and key.startswith("F"):
            folds.append((navs, vti))
            totals.update(path.events)
        summary.append(dict(policy=policy, bps=cost, period=key, completed=complete,
                            start=path.daily[0]["date"] if path.daily else "",
                            through=path.daily[-1]["date"] if path.daily else "",
                            growth=navs[-1]/SEED_CASH-1 if complete else None,
                            vti=vti[-1]/SEED_CASH-1, passive60=.6*(vti[-1]/SEED_CASH-1),
                            relative=navs[-1]/vti[-1]-1 if complete else None,
                            worst_drawdown=max((r["drawdown"] for r in path.daily), default=0.),
                            pause=path.pause, closed=path.events["closed"], entries=path.events["entries"],
                            open_positions=path.daily[-1]["positions"] if path.daily else 0,
                            friction=sum(r["costs"] for r in path.daily),
                            mean_exposure=np.mean([r["held"]/r["equity"] for r in path.daily]) if path.daily else 0.,
                            gross_turnover=sum(f[4]*f[5] for f in path.fills)/SEED_CASH, error=path.error))
    result = statistics(folds) if len(folds) == 4 else {}
    result["events"] = totals
    result["annual"] = {r["period"]: r["growth"] for r in summary if r["period"].isdigit()}
    result["folds"] = [r["relative"] for r in summary if r["period"].startswith("F")]
    result[summary[0]["period"]] = summary[0]
    result["incomplete"] = {k: v.error for k, v in paths.items() if v.error}
    return result, summary


def assess(policy, table):
    base, stress = table[policy][10], table[policy][20]
    valid_years = [x for x in base["annual"].values() if x is not None]
    if "earlier" in base:
        return dict(positive_years=sum(int(x > 0) for x in valid_years),
                    complete_years=len(valid_years),
                    absolute_replication=not (base["incomplete"] or stress["incomplete"])
                    and sum(int(x > 0) for x in valid_years) >= 4
                    and all(v["earlier"]["growth"] > 0 and not drawdown_limit_hit(v["earlier"]["worst_drawdown"])
                            for v in (base, stress)))
    failures = []
    if len(valid_years) != 10:
        failures.append("incomplete years")
    if sum(x > 0 for x in valid_years) < 8:
        failures.append("fewer than eight positive years observed")
    a, b = base["decade"], stress["decade"]
    if a["growth"] is None or b["growth"] is None:
        failures.append("incomplete decade")
    elif min(a["growth"], b["growth"]) <= 0:
        failures.append("decade return")
    if a["pause"] or b["pause"]:
        failures.append("decade risk pause")
    stable = not failures
    if "relative" in base and "relative" in stress:
        checks = {
            "fold gains": base["positive_folds"] >= 3,
            "fold wins": base["fold_wins"] >= 3,
            "total return": base["return"] > 0,
            "relative growth": base["relative"] > 0,
            "stress vs VTI": stress["relative"] > 0,
            "risk": not drawdown_limit_hit(max(base["drawdown"], stress["drawdown"])),
            "rolling consistency": base["win_rate"] >= .6,
            "block resampling": min(base["lower_20"], base["lower_40"]) > 0,
        }
        if policy in PARENTS:
            parent = table[PARENTS[policy]][10]
            checks["volume filter"] = (
                "relative" in parent
                and sum(x > y for x, y in zip(base["folds"], parent["folds"])) >= 3
                and base["relative"] > parent["relative"]
                and base["drawdown"] <= parent["drawdown"]
            )
        failures.extend(k for k, passed in checks.items() if not passed)
    else:
        failures.append("incomplete folds")
    if base["incomplete"] or stress["incomplete"]:
        failures.append("missing observations")
    return dict(positive_years=sum(int(x > 0) for x in valid_years), complete_years=len(valid_years),
                stable_history=stable, screen_pass=not failures, reasons=failures)


def write_csv(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def capture(directory, policy, cost, periods, paths, baseline):
    with (directory / f"{policy}-{cost}-fills.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("period", *FIELDS))
        for name, path in paths.items():
            for trade in path.fills:
                writer.writerow((name, *trade))
    daily = [dict(period=name, **row, vti=baseline[name][t+1])
             for name, path in paths.items() for t, row in enumerate(path.daily)]
    if daily:
        write_csv(directory / f"{policy}-{cost}-daily.csv", daily)
    return summarize(policy, paths, baseline, periods, cost)


def evaluate(market, periods, directory, policies):
    record, detail = {policy: {} for policy in policies}, []
    for bps in COSTS:
        baseline = {name: passive(market, i, j, bps/10_000) for name, (i, j) in periods.items()}
        for policy, rules in policies.items():
            chain, paths = {}, {}
            for name, (i, j) in periods.items():
                paths[name] = result = simulate(market, rules, i, j, bps, **chain)
                if name.startswith("F"):
                    chain = dict(peak=result.peak, wealth=result.wealth, pause=result.pause)
            record[policy][bps], rows = capture(directory, policy, bps, periods, paths, baseline)
            detail.extend(rows)
    write_csv(directory / "periods.csv", detail)
    conclusions = {policy: assess(policy, record) for policy in policies}
    print(json.dumps(conclusions, indent=2))
    (directory / "results.json").write_text(json.dumps(
        {"results": record, "checks": conclusions}, allow_nan=False, indent=2) + "\n")


def locked_batch(protocol, policies):
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    sources = {file: digest(Path(__file__).with_name(file))
               for file in ("swing_data.py", "swing.py", "swing_screen.py", "swing_monthly.py", "snapshot.py")}
    return dict(files=DIGESTS, sources=sources, protocol=digest(protocol),
                candidates=policies, costs_bps=COSTS, seed=SEED, python=platform.python_version(),
                duckdb=duckdb.__version__, numpy=np.__version__, model_calls=0, prompt=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--monthly", action="store_true", help="Run the second, monthly research screen")
    group.add_argument("--earlier", action="store_true", help="Test the one fixed candidate on 2010–14")
    args = parser.parse_args()
    monthly = Monthly() if args.monthly or args.earlier else None
    directory = Path("reports/swing-02") if monthly else ROOT
    policies = monthly.rules if monthly else POLICIES
    if args.earlier:
        policies = {"Defensive-G": policies["Defensive-G"]}
    protocol = directory / ("earlier-protocol.md" if args.earlier else "protocol.md")
    registration = locked_batch(protocol, policies)
    trial = hashlib.sha256(json.dumps(registration, sort_keys=True).encode()).hexdigest()
    root = directory / trial
    root.mkdir(exist_ok=True)
    if (root / "output").is_dir():
        print("Existing batch", root / "output")
        return
    registration["locked_utc"] = datetime.now(timezone.utc).isoformat()
    lock = root / "registered.json"
    if not lock.exists():
        with lock.open("x") as f:
            json.dump(registration, f, indent=2)
    else:
        saved = json.loads(lock.read_text())
        saved.pop("locked_utc")
        if saved != json.loads(json.dumps(locked_batch(protocol, policies))):
            raise ValueError("Inconsistent trial registration")
    print("Registered", root, flush=True)
    try:
        market = prepare(monthly=monthly, earlier=args.earlier)
        periods = intervals(market.dates, args.earlier)
        meta = dict(coverage=market.coverage, intervals={
            k: (str(market.dates[i]), str(market.dates[j-1])) for k, (i, j) in periods.items()})
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            output = Path(tmp) / "output"
            output.mkdir()
            (output / "sample.json").write_text(json.dumps(meta, indent=2))
            evaluate(market, periods, output, policies)
            os.rename(output, root / "output")
    except Exception as exc:
        with (root / "errors.jsonl").open("a") as f:
            f.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(), error=str(exc))) + "\n")
        raise


if __name__ == "__main__":
    main()
