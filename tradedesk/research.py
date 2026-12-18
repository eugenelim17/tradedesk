"""A bounded, idempotent experiment queue. There is deliberately no promotion path."""

import hashlib
import io
import json
import platform
from contextlib import redirect_stdout
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import duckdb
import numpy as np

from replay import swing, swing_data, swing_monthly, swing_screen
from replay.swing import SEED_CASH, passive, simulate
from replay.swing_data import DIGESTS, prepare
from replay.swing_screen import COSTS, SEED, intervals

from . import events, ideas
from .calendar import NY
from .ideas import IDEAS, Challenger, Proposal
from .market import BASELINE, FIRST_REPORT, demo
from .results import equity, prior, result_status, summarize
from .store import encode

MAX_TRIALS = 10
LEASE = timedelta(minutes=30)
PERIOD = "2015–2024"


@dataclass(frozen=True)
class Claim:
    idea: Proposal
    token: str
    fingerprint: str


def _setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS trials(
        token TEXT PRIMARY KEY, slot TEXT UNIQUE NOT NULL, idea TEXT NOT NULL, day TEXT NOT NULL,
        started REAL NOT NULL, fingerprint TEXT NOT NULL, spec TEXT NOT NULL,
        status TEXT NOT NULL, result TEXT, error TEXT)""")


def _register(idea):
    files = [Path(m.__file__) for m in (ideas, events, swing, swing_data, swing_screen, swing_monthly)]
    files.extend([Path(__file__), Path(swing_data.__file__).with_name("snapshot.py")])
    return dict(
        idea=asdict(idea),
        period=PERIOD,
        data=DIGESTS,
        repairs=sorted(events.REPAIRS),
        bps=COSTS,
        seed=SEED,
        code={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        python=platform.python_version(),
        duckdb=duckdb.__version__,
        numpy=np.__version__,
        portfolio="guarded-monthly-20",
        folds=4,
        sessions=126,
        gap=20,
        paths=10000,
    )


def _expire(db, now):
    db.execute(
        """UPDATE trials SET status='Failed', error='Worker timed out before publication'
                  WHERE status='Running' AND started <= ?""",
        ((now - LEASE).timestamp(),),
    )


def _pending(rows):
    seen = {r["idea"] for r in rows}
    return [idea for idea in IDEAS if idea.key not in seen]


def _status(row):
    result = (json.loads(row["result"]) if row["result"] else None) or {}
    return result_status(result) if result else row["status"]


def _unresolved(store, row):
    result = (json.loads(row["result"]) if row["result"] else None) or {}
    if "gaps" in result:
        return result["gaps"]
    # The first few records retain their diagnosis in the sealed raw file only.
    path = store.root / "trials" / row["token"] / "results.json"
    if _status(row) == "Incomplete" and path.is_file():
        raw = path.read_bytes()
        if result.get("digest") == hashlib.sha256(raw).hexdigest():
            return summarize(json.loads(raw), row["idea"])["gaps"]
    return []


def _repair(store, rows):
    for r in rows:
        if _status(r) != "Incomplete" or sum(x["idea"] == r["idea"] for x in rows) != 1:
            continue
        missing = set(_unresolved(store, r))
        previous = set(json.loads(r["spec"]).get("repairs", []))
        if missing and missing <= events.REPAIRS and missing - previous:
            return r["idea"]
    return None


def claim(store, slot, now, *, retry=None):
    """Reserve a unique input and commit its specification before looking at outcomes."""
    now = now.astimezone(NY)
    with store.transaction() as db:
        _setup(db)
        _expire(db, now)
        rows = db.execute("SELECT * FROM trials ORDER BY rowid").fetchall()
        if (
            any(r["status"] == "Running" or r["slot"] == slot for r in rows)
            or sum(r["day"] == str(now.date()) for r in rows) >= MAX_TRIALS
        ):
            return None
        retry = retry or _repair(store, rows)
        if retry:
            attempts = [r for r in rows if r["idea"] == retry]
            if len(attempts) != 1 or _status(attempts[0]) not in ("Failed", "Incomplete"):
                return None
            idea = next(p for p in IDEAS if p.key == retry)
        else:
            pending = _pending(rows)
            if not pending:
                return None
            idea = pending[0]
        spec = encode(_register(idea))
        fingerprint = hashlib.sha256(spec.encode()).hexdigest()
        token = uuid4().hex
        db.execute(
            "INSERT INTO trials VALUES(?,?,?,?,?,?,?,'Running',NULL,NULL)",
            (token, slot, idea.key, str(now.date()), now.timestamp(), fingerprint, spec),
        )
    return Claim(idea, token, fingerprint)


def complete(store, lease, *, result=None, error=None, now=None):
    with store.transaction() as db:
        if result is not None and result["key"] != lease.idea.key:
            raise ValueError("Wrong research policy")
        status = "Failed" if error is not None else result_status(result)
        _expire(db, (now or datetime.now(NY)).astimezone(NY))
        updated = db.execute(
            """UPDATE trials SET status=?, result=?, error=?
            WHERE token=? AND status='Running' AND fingerprint=?""",
            (status, encode(result), error, lease.token, lease.fingerprint),
        )
    # A late publisher must not roll back the timeout by raising inside the transaction.
    if not updated.rowcount:
        raise ValueError("Expired experiment lease")


def _evaluate(store, lease):
    folder = store.root / "trials" / lease.token
    folder.mkdir(parents=True)
    spec = encode(_register(lease.idea))
    if hashlib.sha256(spec.encode()).hexdigest() != lease.fingerprint:
        raise ValueError("Research code changed after registration")
    (folder / "protocol.json").write_text(spec)
    model = Challenger(lease.idea)
    market = prepare(monthly=model)
    events.supplement(market)
    model.finalize(market)
    if market.dates[-1].isoformat() != "2024-12-31":
        raise ValueError("Refusing to score outside registered history")
    with redirect_stdout(io.StringIO()):
        swing_screen.evaluate(market, intervals(market.dates), folder, model.rules)
    raw = (folder / "results.json").read_bytes()
    summary = summarize(json.loads(raw), lease.idea.key)
    return summary | {
        "curve": equity(folder / f"{lease.idea.key}-10-daily.csv"),
        "digest": hashlib.sha256(raw).hexdigest(),
    }


def run_one(store, slot, now=None, *, evaluate=None, retry=None):
    lease = claim(store, slot, now or datetime.now(NY), retry=retry)
    if not lease:
        return None
    try:
        result = evaluate(lease.idea) if evaluate else _evaluate(store, lease)
    except Exception as exc:
        complete(store, lease, now=now, error=str(exc)[:360] or type(exc).__name__)
        raise
    complete(store, lease, now=now, result=result)
    return result


def unavailable():
    return dict(
        baseline=BASELINE,
        runs=[],
        prior=[],
        remaining=0,
        queue=[],
        available=False,
        repair=None,
        unverified=True,
        limit=MAX_TRIALS,
        used=0,
    )


def overview(store, now=None, *, include_prior=True):
    now = (now or datetime.now(NY)).astimezone(NY)
    with store.transaction() as db:
        _setup(db)
        _expire(db, now)
        rows = db.execute("SELECT * FROM trials ORDER BY rowid DESC").fetchall()
    runs = []
    for row in rows:
        item = json.loads(row["spec"])["idea"]
        if row["result"]:
            item.update(json.loads(row["result"]) or {})
        runs.append(
            item
            | dict(
                status=_status(row),
                gaps=_unresolved(store, row),
                registered=row["fingerprint"],
                submitted=row["day"],
                error=row["error"],
                period=PERIOD,
                attempt=row["token"],
                source="Challenger",
            )
        )
    todo = _pending(rows)
    repair = _repair(store, rows)
    if repair:
        todo.insert(0, next(p for p in IDEAS if p.key == repair))
    return dict(
        runs=runs,
        prior=prior() if include_prior else [],
        remaining=len(todo),
        repair=repair,
        queue=list(map(asdict, todo)),
        baseline=BASELINE,
        limit=MAX_TRIALS,
        used=sum(r["day"] == str(now.date()) for r in rows),
        available=all((swing_data.DATA / file).exists() for file in DIGESTS),
    )


def simulated():
    """Exercise the same allocation and fill logic on fictional inputs. No private files."""
    market = demo()
    start = market.dates.index(FIRST_REPORT) + 1
    stop = len(market.dates)
    runs = []
    for idea in [None, IDEAS[0], IDEAS[1], IDEAS[3], IDEAS[5]]:
        model = Challenger(idea) if idea else swing_monthly.Monthly()
        model.set_calendar(market.dates, market.vti.close, 2026)
        market.signals = {key: [[] for _ in market.dates] for key in model.rules}
        for sym, h in market.stocks.items():
            labels = [(item.issuer, item.sector) for item in market.labels[sym]]
            eligible = (h.close >= 5) & (h.turnover >= 5_000_000)
            model.rank(
                sym, labels, eligible, np.isfinite(h.close), h.close, h.close, h.split, market.signals
            )
        key = idea.key if idea else BASELINE
        if idea:
            model.finalize(market)
        else:
            for matches in market.signals[key]:
                matches.sort(key=lambda s: (-s.score, s.symbol))
        base, stress = (simulate(market, model.rules[key], start, stop, bps) for bps in COSTS)
        index = passive(market, start, stop, 0.001)
        runs.append(
            dict(
                name=idea.name if idea else "Low volatility · guarded",
                key=key,
                hypothesis=idea.hypothesis if idea else "Lowest volatility with a market trend filter.",
                period="Oct–Dec 2026",
                growth=base.navs[-1] / SEED_CASH - 1,
                status="Simulation",
                stress=stress.navs[-1] / SEED_CASH - 1,
                vti=index[-1] / SEED_CASH - 1,
                drawdown=max(r["drawdown"] for r in base.daily),
                trades=base.events["closed"],
                curve=[[r["date"], r["equity"], index[i + 1]] for i, r in enumerate(base.daily)],
                source="Fictional data",
                cost=sum(r["costs"] for r in base.daily),
            )
        )
    return dict(baseline=BASELINE, runs=runs, prior=[], remaining=0, queue=[], available=False)
