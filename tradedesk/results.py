"""Read the original immutable comparison when the private research files exist."""

import csv
import hashlib
import json
from pathlib import Path

from .market import BASELINE

ORIGINAL = (
    (
        "reports/swing-01/0e89cd93fd6c7d93424f73cb8070097f03e62db5c09eee94c3604ef96eaa77ef",
        "e224afdcef524e1d3e74b1260a05ee40bb0873553d33ff89128a79a33d3bfc28",
    ),
    (
        "reports/swing-02/4b0f568cb735968e25eb9bffbb02425c03d33f89d634914a6f98cb9510b1b684",
        "94f7237fd30b9cfba47dd7bc4f8d1852fb37232adde8247026a60df9d05ef567",
    ),
    (
        "reports/swing-02/9e7d1f02f46fa71a5a572a151f7824a5e1f6fa2b25e1be53abb3b117fb1aa629",
        "cc32e471a0d561c8e1b1832948ac998823b06414fc7c5965e822d6fa23e391cf",
    ),
)
NAMES = {
    "B5": "Breakout · 5 days",
    "B5V": "Volume breakout · 5 days",
    "B20": "Breakout · 20 days",
    "B20V": "Volume breakout · 20 days",
    "P5": "Pullback · 5 days",
    "P10": "Pullback · 10 days",
    "P10V": "Volume pullback · 10 days",
    "P20": "Pullback · 20 days",
    "BP": "Breakout first",
    "PB": "Pullback first",
    "Defensive": "Low volatility",
    "Momentum": "Momentum",
    "High": "Near high",
    "Steady": "Steady trend",
    "Reversal": "Reversal",
}


def summarize(data, key):
    record = data["results"][key]
    a, b = record["10"], record["20"]
    main = a["decade"]
    check = data["checks"][key]
    gaps = sorted(set(a["incomplete"].values()) | set(b["incomplete"].values()))
    return dict(
        key=key,
        growth=main["growth"],
        stress=b["decade"]["growth"],
        vti=main["vti"],
        gaps=gaps,
        drawdown=main["worst_drawdown"],
        stressDrawdown=b["decade"]["worst_drawdown"],
        paused=main["pause"],
        trades=main["closed"],
        cost=main["friction"],
        exposure=main["mean_exposure"],
        years=check["positive_years"],
        annual=a["annual"],
        passed=check["screen_pass"],
        reasons=check["reasons"],
        wins=a.get("fold_wins"),
        folds=a.get("positive_folds"),
        validation=a.get("return"),
        relative=a.get("relative"),
        winRate=a.get("win_rate"),
        stressRelative=b.get("relative"),
        lower20=a.get("lower_20"),
        lower40=a.get("lower_40"),
        period="2015–2024",
    )


def equity(path):
    """Month-end samples of the continuous account, not compounded annual restarts."""
    closes = {}
    with path.open() as f:
        for r in csv.DictReader(f):
            if r["period"] == "decade":
                closes[r["date"][:7]] = [r["date"], float(r["equity"]), float(r["vti"])]
    return list(closes.values())


def result_status(result):
    if result.get("gaps") or any(
        reason == "missing observations" or reason.startswith("incomplete ")
        for reason in result.get("reasons", ())
    ):
        return "Incomplete"
    return "Review" if result["passed"] else "Rejected"


def prior():
    rows = {}
    for i, (folder, expected) in enumerate(ORIGINAL):
        source = Path(folder) / "output" / "results.json"
        if not source.exists():
            continue
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("Original results have changed. Refusing to import that comparison")
        result = json.loads(raw)
        if i == 2:
            if BASELINE in rows:
                earlier = result["results"][BASELINE]["10"]["earlier"]
                rows[BASELINE]["earlier"] = dict(
                    growth=earlier["growth"],
                    vti=earlier["vti"],
                    years=result["checks"][BASELINE]["positive_years"],
                )
            continue
        for key in result["results"]:
            record = summarize(result, key)
            name = NAMES[key.removesuffix("-G")] + (" · guarded" if key.endswith("-G") else "")
            rows[key] = record | dict(
                name=name,
                status=result_status(record),
                source="Original screen",
                registered=Path(folder).name,
            )
            if key == BASELINE:
                csv_path = source.with_name("Defensive-G-10-daily.csv")
                if (
                    csv_path.exists()
                    and hashlib.sha256(csv_path.read_bytes()).hexdigest()
                    == "d0d5e07e5cd256c112926c00cbd92e0dc9dcb6bf241210f42274f2287d30368c"
                ):
                    rows[key]["curve"] = equity(csv_path)
    return sorted(rows.values(), key=lambda r: r["key"] != BASELINE)
