"""Run a bounded batch or open a local TradeDesk session."""

from argparse import ArgumentParser
from pathlib import Path

from .audit import audit
from .batch import Options, daily, republish, research_batch
from .research import overview
from .store import Store, encode


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["batch", "serve", "research", "audit"])
    parser.add_argument("--open", action="store_true", help="Open the loopback app in a browser")
    parser.add_argument("--port", type=int, default=9417, help="Use 0 for an available port")
    parser.add_argument("--demo", action="store_true", help="Use an offline, fictional portfolio")
    parser.add_argument("--state", type=Path, help="Private persistent working directory")
    parser.add_argument("--output", type=Path, help="Report directory")
    parser.add_argument("--csv", type=Path, help="User supplied common stocks and VTI")
    parser.add_argument("--refresh", action="store_true", help="Download the public daily archive")
    parser.add_argument(
        "--massive",
        action="store_true",
        help="Opt into one new fixed-universe day using TRADEDESK_MASSIVE_KEY",
    )
    parser.add_argument(
        "--trials",
        type=int,
        choices=range(4),
        help="Daily experiment slots. Defaults to zero when browsing and one otherwise.",
    )
    parser.add_argument("--retry", help="Retry one failed or incomplete experiment by key")
    args = parser.parse_args()
    if args.trials is None:
        args.trials = 0 if args.command in ("serve", "audit") else 1
    name = "tradedesk-demo" if args.demo else "tradedesk"
    cfg = Options(
        "demo" if args.demo else "paper",
        args.state or Path("data") / name,
        args.output or Path("reports") / name,
        args.csv,
        args.massive,
    )
    try:
        if args.command == "audit":
            if args.refresh or args.csv or args.open or args.massive or args.retry or args.trials:
                parser.error("Audit only reads the saved book and reports")
            print(encode(audit(cfg)))
            return
        if args.command == "research":
            if args.refresh or args.csv or args.demo or args.open or args.massive:
                parser.error("Research only uses the fixed private archive")
            warnings = research_batch(cfg, args.trials, retry=args.retry)
            store = Store(cfg.root)
            with store.transaction(write=False) as db:
                exists = db.execute("SELECT 1 FROM days WHERE mode='paper' LIMIT 1").fetchone()
            if exists:
                report = republish(cfg, warnings)
                warnings = report["warnings"]
                lab = report["lab"]
            else:
                lab = overview(store, include_prior=False)
            print(lab["used"], "attempts today ·", lab["remaining"], "queued")
            for warning in warnings:
                print(warning)
            return
        report = daily(cfg, refresh=args.refresh, trials=args.trials, retry=args.retry)
    except (ValueError, OSError, ArithmeticError) as exc:
        parser.error(str(exc))
    day = report["days"][-1]
    print(
        cfg.mode,
        day["date"],
        "stale" if report["stale"] else "complete",
        "paper",
        format(day["nav"], ",.2f"),
        "orders",
        len(day["orders"]),
    )
    print(cfg.output / "index.html")
    for warning in report["warnings"]:
        print(warning)
    if args.command == "serve":
        from .server import serve

        serve(cfg, report, args.port, args.open)


if __name__ == "__main__":
    main()
