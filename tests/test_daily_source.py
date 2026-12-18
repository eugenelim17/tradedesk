"""Synthetic grouped data. These tests must never contact a provider."""

import json
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tradedesk.batch import Options, daily
from tradedesk.calendar import NY
from tradedesk.market import demo
from tradedesk.supplement import download, extend, validate

DAY = date(2026, 12, 17)
NOW = datetime(2026, 12, 18, 6, tzinfo=NY)


def response(rows):
    return dict(status="OK", results=rows)


def fixtures(market):
    stamp = int(datetime(2026, 12, 17, 16, tzinfo=NY).timestamp() * 1000)
    quotes = [
        dict(T=s, o=20.0, h=22.0, l=18.0, c=21.0, t=stamp, v=5e6) for s in list(market.stocks) + ["VTI"]
    ]
    return (
        dict(response(quotes), adjusted=False, resultsCount=len(quotes)),
        response(
            [dict(id="a", ticker="NVLE", ex_dividend_date=str(DAY), currency="USD", cash_amount=0.4)]
        ),
        response([dict(id="b", ticker="OVRN", execution_date=str(DAY), split_from=1, split_to=2)]),
    )


class DailySourceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.market = demo()
        self.market.mode = "paper"
        self.sample = fixtures(self.market)

    def test_adds_exactly_one_session_and_replays_cache_without_network(self):
        t = len(self.market.dates) - 1
        digest = self.market.fingerprint(t)
        with patch("tradedesk.supplement.download", return_value=self.sample) as fake:
            m = extend(self.market, self.root, NOW, fetch=True)
            self.assertEqual(m.dates[-1], DAY)
            self.assertEqual(m.stocks["OVRN"].split[-1], 2)
            self.assertEqual(m.stocks["NVLE"].dividend[-1], 0.4)
            self.assertEqual(m.fingerprint(t), digest)
            cached = demo()
            cached.mode = "paper"
            other = extend(cached, self.root, NOW, fetch=True)
            self.assertEqual(m.fingerprint(t + 1), other.fingerprint(t + 1))
            fake.assert_called_once_with(DAY)
        self.assertEqual(len(list(self.root.glob("*.json"))), 1)

    def test_fail_closed_on_wrong_dates_duplicate_or_incomplete_bars(self):
        members = set(self.market.stocks) | {"VTI"}
        for kind in (
            "missing",
            "duplicate",
            "nan",
            "future",
            "split",
            "action",
            "currency",
            "pagination",
            "status",
        ):
            bars, divs, splits = fixtures(self.market)
            if kind == "missing":
                bars["results"].pop()
            if kind == "duplicate":
                bars["results"].append(bars["results"][0])
            if kind == "nan":
                bars["results"][0]["h"] = float("nan")
            if kind == "future":
                bars["results"][0]["t"] += 86400000
            if kind == "split":
                bars["adjusted"] = True
            if kind == "action":
                divs["results"] *= 2
            if kind == "currency":
                divs["results"][0]["currency"] = "EUR"
            if kind == "pagination":
                splits["next_url"] = "https://example.test"
            if kind == "status":
                bars["status"] = "ERROR"
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate(DAY, members, bars, divs, splits)

    def test_no_early_request_or_key_disclosure(self):
        with patch("tradedesk.supplement.download") as fake:
            before = datetime(2026, 12, 17, 18, 0, tzinfo=NY)
            m = extend(self.market, self.root, before, fetch=True)
            self.assertEqual(m.dates[-1], date(2026, 12, 16))
            fake.assert_not_called()
        with patch.dict("os.environ", {"TRADEDESK_MASSIVE_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "TRADEDESK_MASSIVE_KEY"):
                download(DAY)

    def test_reject_changed_cache(self):
        with patch("tradedesk.supplement.download", return_value=self.sample):
            extend(self.market, self.root, NOW, fetch=True)
        path = next(self.root.glob("*.json"))
        payload = json.loads(path.read_text())
        payload["bars"]["NVLE"]["close"] += 0.01
        path.write_text(json.dumps(payload))
        with self.assertRaisesRegex(ValueError, "changed"):
            extend(demo(), self.root, NOW)

    def test_one_new_day_then_an_offline_open_preserves_the_same_decision(self):
        cfg = Options("paper", self.root / "ledger", self.root / "output", self.root / "seed.csv", True)

        def seed(_):
            m = demo()
            m.mode = "paper"
            return m

        with (
            patch("tradedesk.feeds.csv_market", side_effect=seed),
            patch("tradedesk.supplement.download", return_value=self.sample) as network,
        ):
            fresh = daily(cfg, now=NOW)
            self.assertEqual(fresh["days"][-1]["date"], str(DAY))
            self.assertTrue(fresh["days"][-1]["timely"])
            local = Options("paper", cfg.root, cfg.output, cfg.csv)
            self.assertEqual(fresh, daily(local, now=NOW))
            network.assert_called_once()
