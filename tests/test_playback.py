import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from replay.verify_demo import verify_demo
from tradedesk.book import build, view
from tradedesk.market import demo
from tradedesk.store import Store
from tradedesk.watch import levels, watchlist


class PlaybackTest(unittest.TestCase):
    def test_twenty_independently_priced_reports_match(self):
        from replay.verify_demo import verify_matrix

        check = verify_matrix()
        self.assertEqual((check["passed"], check["total"]), (20, 20))

    def test_one_sealed_decision_two_distinct_fills(self):
        proof = verify_demo()
        self.assertEqual(proof["shares"], 9)
        self.assertAlmostEqual(proof["limit"], 103.0)
        self.assertEqual(proof["holding"], 20)
        self.assertEqual(proof["a"]["sealed"], proof["b"]["sealed"])
        self.assertEqual(proof["a"]["entryCount"], 1)
        self.assertEqual(proof["b"]["entryCount"], 1)
        self.assertAlmostEqual(proof["a"]["pnl"], -1.836)
        self.assertAlmostEqual(proof["b"]["pnl"], 16.182)
        self.assertAlmostEqual(proof["a"]["cash"], proof["a"]["retried"])
        self.assertTrue(proof["staleBlocked"])

    def test_near_and_strict_trigger_boundaries(self):
        self.assertEqual(levels(100, 100, 100, 99)[0]["state"], "Near")
        self.assertEqual(levels(100.01, 100, 100, 99)[0]["state"], "Triggered")
        self.assertEqual(levels(97, 103, 100, 94)[0]["kind"], "Pullback")
        self.assertEqual(levels(97, 103, 100, 94)[0]["state"], "Triggered")
        self.assertEqual(levels(98.25, 103, 100, 96)[0]["state"], "Near")
        self.assertFalse(levels(97, 103, 100, 97))
        self.assertFalse(levels(94, 103, 100, 99))

    def test_simulation_excludes_held_or_ordered_and_keeps_research_separate(self):
        with TemporaryDirectory() as tmp:
            market = demo()
            store = Store(Path(tmp))
            build(store, market)
            days = view(store, "demo")["days"]
            self.assertTrue(any(d["watch"]["items"] for d in days))
            for d in days:
                watch = d["watch"]["items"]
                self.assertLessEqual(len(watch), 20)
                issuers = [row["issuer"] for row in watch]
                self.assertEqual(len(issuers), len(set(issuers)))
                self.assertFalse(
                    {r["symbol"] for r in watch} & {p["symbol"] for p in d["orders"] + d["positions"]}
                )
            day = days[0]
            t = market.dates.index(date.fromisoformat(day["date"]))
            initial = watchlist(market, t, day)
            for h in market.stocks.values():
                h.close[t + 1 :] *= 5
                h.high[t + 1 :] *= 6
            self.assertEqual(initial, watchlist(market, t, day))

    def test_scheduled_sale_is_visible_at_the_prior_close(self):
        with TemporaryDirectory() as tmp:
            market = demo()
            store = Store(Path(tmp))
            build(store, market)
            days = view(store, "demo")["days"]
            self.assertTrue(any(r["action"] == "Sell" for d in days for r in d["ranks"]))
            for d, nxt in zip(days, days[1:]):
                for trade in nxt["fills"]:
                    if trade["kind"] == "time":
                        self.assertEqual(
                            next(r["action"] for r in d["ranks"] if r["symbol"] == trade["symbol"]),
                            "Sell",
                        )
