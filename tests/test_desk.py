"""Behavioral contract for the TradeDesk paper workflow."""

import json
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from replay.swing import MissingQuote
from replay.swing_monthly import Monthly
from tradedesk.book import build, view
from tradedesk.calendar import NY, latest_close, next_session, published_in_time
from tradedesk.market import BASELINE, demo, screen, signals
from tradedesk.store import Store


class CalendarTest(unittest.TestCase):
    def test_early_close_and_holiday(self):
        early = date(2026, 11, 27)
        self.assertEqual(latest_close(datetime(2026, 11, 27, 12, 59, tzinfo=NY)), date(2026, 11, 25))
        self.assertEqual(latest_close(datetime(2026, 11, 27, 13, 0, tzinfo=NY)), early)
        self.assertEqual(next_session(date(2026, 12, 24)), date(2026, 12, 28))
        self.assertTrue(published_in_time(early, datetime(2026, 11, 30, 6, 59, tzinfo=NY)))
        self.assertFalse(published_in_time(early, datetime(2026, 11, 30, 7, 1, tzinfo=NY)))

    def test_weekend_and_stale_data(self):
        self.assertEqual(latest_close(datetime(2026, 12, 19, 8, tzinfo=NY)), date(2026, 12, 18))
        self.assertFalse(published_in_time(date(2026, 12, 16), datetime(2026, 12, 18, 6, tzinfo=NY)))


class BookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.market = demo()

    def test_prior_close_only(self):
        m = self.market
        t = m.dates.index(date(2026, 11, 30))
        before = screen(m, t)
        self.assertGreater(len(before), 20)
        self.assertTrue(all(s["vol"] > 0 for s in before if s["eligible"]))
        self.assertEqual(
            [s["vol"] for s in before if s["eligible"]],
            sorted(s["vol"] for s in before if s["eligible"]),
        )
        m.stocks[before[0]["symbol"]].close[t + 1 :] *= 4
        self.assertEqual(before, screen(m, t))

    def test_exact_month_end_match_to_original_research_engine(self):
        m = self.market
        t = m.dates.index(date(2026, 11, 30))
        expected = {key: [[] for _ in m.dates] for key in Monthly.rules}
        model = Monthly()
        model.set_calendar(m.dates, m.vti.close, 2026)
        for symbol, h in m.stocks.items():
            ids = [(a.issuer, a.sector) for a in m.labels[symbol]]
            eligible = (h.close >= 5) & (h.turnover >= 5e6)
            model.rank(symbol, ids, eligible, np.isfinite(h.close), h.close, h.close, h.split, expected)
        original = sorted(expected[BASELINE][t], key=lambda s: (-s.score, s.symbol))
        ranked = signals(screen(m, t))
        self.assertGreater(len(original), 20)
        self.assertEqual([s.symbol for s in ranked], [s.symbol for s in original])
        for a, b in zip(ranked, original, strict=True):
            self.assertAlmostEqual(a.weight_limit, b.weight_limit)
            self.assertAlmostEqual(a.score, b.score)

    def test_replay_is_idempotent_and_timing_is_monthly(self):
        build(self.store, self.market)
        first = view(self.store, "demo")
        build(self.store, self.market)
        self.assertEqual(first, view(self.store, "demo"))
        self.assertGreaterEqual(len(first["days"]), 40)
        self.assertTrue(any(day["orders"] for day in first["days"]))
        for day in first["days"]:
            if day["orders"]:
                self.assertNotEqual(day["date"][:7], day["next"][:7])
                self.assertTrue(day["trend"])
                self.assertLessEqual(len(day["orders"]), 5)
                self.assertLessEqual(
                    sum(r["qty"] * r["limit"] for r in day["orders"]), day["nav"] * 0.60 + 0.01
                )
                self.assertGreaterEqual(day["nav"], day["cash"])
        self.assertTrue(any(day["fills"] for day in first["days"]))

    def test_last_mark_blocks_stale_private_orders(self):
        m = self.market
        m.mode = "paper"
        build(self.store, m, now=datetime(2026, 12, 21, 6, tzinfo=NY))
        report = view(self.store, "paper", now=datetime(2026, 12, 21, 6, tzinfo=NY))
        self.assertTrue(report["stale"])
        self.assertFalse(report["days"][-1]["orders"])

    def test_a_revised_cutoff_cannot_overwrite_a_sealed_book(self):
        build(self.store, self.market)
        old = view(self.store, "demo")
        self.market.stocks[old["days"][-1]["ranks"][0]["symbol"]].close[-1] += 2
        with self.assertRaisesRegex(ValueError, "changed"):
            build(self.store, self.market)
        self.assertEqual(old, view(self.store, "demo"))

    def test_recovery_and_no_postcutoff_leak(self):
        m = self.market
        build(self.store, m, end=date(2026, 11, 30))
        partial = view(self.store, "demo")
        self.assertEqual(partial["days"][-1]["date"], "2026-11-30")
        build(self.store, m)
        after = view(self.store, "demo")
        self.assertEqual(partial["days"], after["days"][: len(partial["days"])])
        full = Store(Path(self.tmp.name) / "other")
        build(full, m)
        self.assertEqual(after, view(full, "demo"))
        json.dumps(after, allow_nan=False)

    def test_gap_cash_stop_and_settlement_across_restarts(self):
        m = self.market
        first = date(2026, 9, 30)
        t = m.dates.index(first)
        build(self.store, m, end=first)
        decision = view(self.store, "demo")["days"][-1]
        a, b = [o["symbol"] for o in decision["orders"][:2]]
        m.stocks[a].opening[t + 1] *= 1.10
        m.stocks[b].close[t + 1] *= 0.9
        build(self.store, m, end=m.dates[t + 1])
        day = view(self.store, "demo")["days"][-1]
        self.assertIn(a, day["cancelled"])
        self.assertEqual(next(r for r in day["ranks"] if r["symbol"] == b)["action"], "Sell")
        build(self.store, m, end=m.dates[t + 2])
        day = view(self.store, "demo")["days"][-1]
        self.assertEqual(day["fills"][0]["kind"], "stop")
        self.assertGreater(day["unsettled"], 0)
        build(self.store, m, end=m.dates[t + 3])
        settled = view(self.store, "demo")["days"][-1]
        self.assertAlmostEqual(settled["cash"], day["cash"] + day["unsettled"])

    def test_held_bar_failure_rolls_back_whole_batch(self):
        m = self.market
        build(self.store, m, end=date(2026, 9, 30))
        initial = view(self.store, "demo")
        sym = initial["days"][0]["orders"][0]["symbol"]
        m.stocks[sym].close[m.dates.index(date(2026, 10, 5))] = float("nan")
        with self.assertRaises(MissingQuote):
            build(self.store, m)
        self.assertEqual(initial, view(self.store, "demo"))

    def test_catch_up_does_not_backdate_buys(self):
        m = self.market
        m.mode = "paper"
        now = datetime(2026, 12, 1, 6, tzinfo=NY)
        build(self.store, m, end=date(2026, 11, 30), now=now)
        days = view(self.store, "paper", now=now)["days"]
        self.assertTrue(days[-1]["orders"])
        self.assertFalse(any(x["orders"] for x in days[:-1]))
        self.assertFalse(any(x["fills"] for x in days))

    def test_latched_drawdown_pause_carries_no_new_orders(self):
        m = self.market
        start = m.dates.index(date(2026, 10, 1))
        for stock in m.stocks.values():
            stock.close[start] *= 0.67
        build(self.store, m, end=m.dates[start])
        build(self.store, m)
        days = view(self.store, "demo")["days"]
        self.assertEqual(days[1]["paused"], "2026-10-01")
        self.assertTrue(all(d["paused"] and not d["orders"] for d in days[1:]))
        self.assertFalse(days[-1]["positions"])
