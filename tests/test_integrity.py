"""Adversarial cases at signal, publication and execution boundaries."""

import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from replay.swing import Account, Order, execute, simulate
from replay.swing_data import Signal
from tradedesk import book
from tradedesk.batch import Options, daily, publish
from tradedesk.calendar import NY
from tradedesk.market import FIRST_REPORT, POLICY, demo
from tradedesk.store import Store, encode

EARLY = datetime(2026, 10, 1, 6, 59, tzinfo=NY)
LATE = datetime(2026, 10, 1, 17, 0, tzinfo=NY)


class IntegrityTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Options(
            "paper", Path(tmp.name) / "state", Path(tmp.name) / "out", Path(tmp.name) / "private.csv"
        )
        self.s = Store(self.cfg.root)
        self.m = demo()
        self.t = self.m.dates.index(FIRST_REPORT)

    def test_exactly_eight_percent_latches_before_any_new_buys(self):
        _, earlier = book.close_session(self.m, self.t - 1, EARLY, None)
        stored = json.loads(earlier)
        stored["account"].update(cash=9200.0, nav=9200.0)
        payload, _ = book.close_session(self.m, self.t, EARLY, {"state": encode(stored)})
        day = json.loads(payload)
        self.assertEqual(day["paused"], str(FIRST_REPORT))
        self.assertEqual(day["orders"], [])
        stored["account"].update(cash=9200.01, nav=9200.01)
        payload, _ = book.close_session(self.m, self.t, EARLY, {"state": encode(stored)})
        self.assertEqual(json.loads(payload)["paused"], "")

    def test_historical_simulation_uses_inclusive_risk_boundary(self):
        path = simulate(self.m, POLICY, self.t, self.t + 1, 10, wealth=0.92)
        self.assertEqual(path.pause, str(FIRST_REPORT))

    def test_exact_stop_threshold_includes_fill_cost(self):
        symbol = "NVLE"
        signal = Signal(symbol, "0", "Utilities", 0.0, False)
        stock = self.m.stocks[symbol]
        stock.opening[self.t] = 200.0
        for price, expected in [(190.19, True), (190.1901, False)]:
            stock.close[self.t] = price
            account = Account()
            execute(self.m, self.t, account, [Order(signal, 1, 206.0, 20)], 0.001, False, [])
            self.assertEqual(account.positions[symbol].exit_next, expected)

    def test_reused_ticker_cannot_receive_original_issuer_order(self):
        book.build(self.s, self.m, end=FIRST_REPORT)
        order = book.view(self.s, "demo")["days"][-1]["orders"][0]
        symbol = order["symbol"]
        identities = self.m.labels[symbol]
        identities[self.t + 1] = replace(identities[self.t], issuer="new")
        book.build(self.s, self.m, end=self.m.dates[self.t + 1])
        day = book.view(self.s, "demo")["days"][-1]
        self.assertIn(symbol, day["cancelled"])
        self.assertFalse(any(f["symbol"] == symbol for f in day["fills"]))
        self.assertFalse(next(r for r in day["ranks"] if r["symbol"] == symbol)["eligible"])

    def test_member_removal_with_continuous_bars_preserves_holding(self):
        book.build(self.s, self.m, end=self.m.dates[self.t + 1])
        position = book.view(self.s, "demo")["days"][-1]["positions"][0]
        sym = position["symbol"]
        self.m.labels[sym][self.t + 2] = None
        book.build(self.s, self.m, end=self.m.dates[self.t + 2])
        today = book.view(self.s, "demo")["days"][-1]
        self.assertIn(sym, {p["symbol"] for p in today["positions"]})
        row = next(r for r in today["ranks"] if r["symbol"] == sym)
        self.assertFalse(row["eligible"])
        self.assertIn(row["action"], {"Hold", "Sell"})

    def test_legacy_observations_get_a_supplement_without_rewriting_the_original(self):
        book.build(self.s, self.m, end=FIRST_REPORT)
        v1 = self.m.fingerprint(self.t, legacy=True)
        with self.s.transaction() as db:
            db.execute("UPDATE days SET digest=?", (v1,))
            original = tuple(db.execute("SELECT * FROM days").fetchone())
        book.build(self.s, self.m, end=FIRST_REPORT)
        with self.s.transaction(write=False) as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM days").fetchone()), original)
        self.m.stocks["NVLE"].volume[self.t] += 1
        with self.assertRaisesRegex(ValueError, "changed"):
            book.build(self.s, self.m, end=self.m.dates[self.t + 1])

    def test_unresolved_identity_on_holding_rolls_back(self):
        book.build(self.s, self.m, end=self.m.dates[self.t + 1])
        before = book.view(self.s, "demo")
        symbol = before["days"][-1]["positions"][0]["symbol"]
        ids = self.m.labels[symbol]
        ids[self.t + 2] = replace(ids[self.t], issuer="reused")
        with self.assertRaisesRegex(ValueError, "issuer"):
            book.build(self.s, self.m, end=self.m.dates[self.t + 2])
        self.assertEqual(before, book.view(self.s, "demo"))

    def test_expired_json_is_read_only_but_saved_instructions_can_still_settle(self):
        m = self.m
        m.mode = "paper"
        book.build(self.s, m, now=EARLY, end=FIRST_REPORT)
        active = book.view(self.s, "paper", now=EARLY)
        orders = active["days"][-1]["orders"]
        self.assertTrue(orders)
        report = book.view(self.s, "paper", now=LATE)
        report["lab"] = {"runs": [], "remaining": 0}
        publish(self.cfg, report)
        exported = json.loads((self.cfg.output / "summary.json").read_text())
        self.assertTrue(exported["stale"])
        self.assertFalse(exported["latest"]["orders"], "Expired orders escaped into latest JSON")
        self.assertFalse(
            any(r["action"] in ("Buy", "Hold", "Sell") for r in exported["latest"]["ranks"])
        )
        book.build(self.s, m, now=LATE, end=m.dates[self.t + 1])
        after = book.view(self.s, "paper", now=LATE)["days"][-1]
        self.assertEqual(len(after["fills"]), len(orders))

    def test_partial_day_masks_held_ratings_but_retains_exit_alerts(self):
        m = self.m
        m.mode = "paper"
        book.build(self.s, m, now=EARLY, end=FIRST_REPORT)
        sym = book.view(self.s, "paper", now=EARLY)["days"][-1]["orders"][0]["symbol"]
        m.stocks[sym].close[self.t + 1] *= 0.9
        m.stocks["DNLM"].close[self.t + 1] = float("nan")
        book.build(self.s, m, now=LATE, end=m.dates[self.t + 1])
        report = book.view(self.s, "paper", now=LATE)
        day = report["days"][-1]
        self.assertEqual(day["missing"], 1)
        self.assertFalse(any(r["action"] in ("Buy", "Hold", "Sell") for r in day["ranks"]))
        self.assertIn(sym, {p["symbol"] for p in day["positions"] if p["exiting"]})
        report["lab"] = {"runs": [], "remaining": 0}
        publish(self.cfg, report)
        brief = (self.cfg.output / "morning.md").read_text()
        self.assertIn("Exit alert", brief)
        self.assertNotIn(" · Hold · ", brief)

    def test_failed_publication_does_not_leave_an_executable_order(self):
        m = self.m
        m.mode = "paper"
        m.dates = m.dates[: self.t + 1]
        with patch("tradedesk.feeds.csv_market", return_value=m):
            with patch("tradedesk.batch.publish", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    daily(self.cfg, now=EARLY)
            late = daily(self.cfg, now=EARLY + timedelta(minutes=2))
        self.assertFalse(late["days"][-1]["orders"])
        self.assertFalse(late["days"][-1]["timely"])

    def test_cutoff_crossed_during_publication_cannot_be_backdated(self):
        m = self.m
        m.mode = "paper"
        m.dates = m.dates[: self.t + 1]

        class Clock(datetime):
            tick = EARLY

            @classmethod
            def now(cls, tz):
                return cls.tick

        def slow_publish(cfg, report):
            publish(cfg, report)
            Clock.tick = EARLY + timedelta(minutes=2)

        with (
            patch("tradedesk.batch.datetime", Clock),
            patch("tradedesk.book.datetime", Clock),
            patch("tradedesk.feeds.csv_market", return_value=m),
            patch("tradedesk.batch.publish", side_effect=slow_publish),
        ):
            report = daily(self.cfg)
        self.assertFalse(report["days"][-1]["timely"])
        self.assertFalse(json.loads((self.cfg.output / "summary.json").read_text())["latest"]["orders"])
        with self.s.transaction(write=False) as db:
            self.assertFalse(json.loads(db.execute("SELECT state FROM days").fetchone()[0])["orders"])

    def test_failed_refresh_quarantines_latest_view_until_successful_source_check(self):
        from dataclasses import replace

        from tradedesk.batch import snapshot

        m = self.m
        m.mode = "paper"
        m.dates = m.dates[: self.t + 1]
        cfg = replace(self.cfg, csv=None)
        with (
            patch("tradedesk.feeds.refresh", return_value=cfg.root / "seed"),
            patch("tradedesk.feeds.archive", return_value=m),
        ):
            original = daily(cfg, refresh=True, now=EARLY)
            self.assertTrue(original["days"][-1]["orders"])
            with patch("tradedesk.feeds.refresh", side_effect=ValueError("Inconsistent market data")):
                with self.assertRaisesRegex(ValueError, "Inconsistent"):
                    daily(cfg, refresh=True, now=EARLY)
            for report in (snapshot(cfg, EARLY), json.loads((cfg.output / "summary.json").read_text())):
                day = report["days"][-1] if "days" in report else report["latest"]
                self.assertFalse(day["orders"])
                self.assertFalse(any(r["action"] == "Buy" for r in day["ranks"]))
                self.assertTrue(report["hold"])
            restored = daily(cfg, refresh=True, now=EARLY)
            self.assertEqual(restored["days"][-1]["orders"], original["days"][-1]["orders"])

    def test_check_cutoff_after_feed_download(self):
        m = self.m
        m.mode = "paper"
        m.dates = m.dates[: self.t + 1]

        class Clock(datetime):
            tick = EARLY

            @classmethod
            def now(cls, tz):
                return cls.tick

        def slow_feed(_):
            Clock.tick = EARLY + timedelta(minutes=2)
            return m

        with (
            patch("tradedesk.batch.datetime", Clock),
            patch("tradedesk.book.datetime", Clock),
            patch("tradedesk.feeds.csv_market", side_effect=slow_feed),
        ):
            report = daily(self.cfg)
        day = report["days"][-1]
        self.assertFalse(day["timely"])
        self.assertFalse(day["orders"])

    def test_damaged_prior_does_not_stop_delivery(self):
        self.m.mode = "paper"
        self.m.dates = self.m.dates[: self.t + 1]
        directory = self.cfg.root / "prior"
        (directory / "output").mkdir(parents=True)
        (directory / "output" / "results.json").write_text("{}")
        with (
            patch("tradedesk.feeds.csv_market", return_value=self.m),
            patch("tradedesk.results.ORIGINAL", [(str(directory), "bad hash")]),
        ):
            result = daily(self.cfg, now=EARLY)
        self.assertTrue(result["days"][-1]["orders"])
        self.assertFalse(result["lab"]["prior"])
        self.assertIn("research", " ".join(result["warnings"]).lower())
        self.assertTrue((self.cfg.output / "morning.md").exists())

    def test_damaged_trial_cannot_block_delivery_or_start_more_work(self):
        from tradedesk.research import claim

        self.m.mode = "paper"
        self.m.dates = self.m.dates[: self.t + 1]
        claim(self.s, "input", EARLY)
        with self.s.transaction() as db:
            db.execute("UPDATE trials SET status='Rejected',result='{'")
        with (
            patch("tradedesk.feeds.csv_market", return_value=self.m),
            patch("tradedesk.research.run_one") as run,
        ):
            result = daily(self.cfg, now=EARLY, trials=1)
        run.assert_not_called()
        self.assertTrue(result["days"][-1]["orders"])
        self.assertFalse(result["lab"]["available"])
        self.assertIn("research", " ".join(result["warnings"]).lower())
        self.assertTrue((self.cfg.output / "morning.md").exists())

    def test_watchlist_high_revision_cannot_silently_change_what_was_known(self):
        book.build(self.s, self.m, end=FIRST_REPORT)
        self.m.stocks["NVLE"].high[self.t - 3] *= 2
        with self.assertRaisesRegex(ValueError, "changed"):
            book.build(self.s, self.m, end=FIRST_REPORT)

    def test_last_day_volume_revision_also_requires_review(self):
        book.build(self.s, self.m, end=FIRST_REPORT)
        self.m.stocks["NVLE"].volume[self.t] *= 0.01
        with self.assertRaisesRegex(ValueError, "changed"):
            book.build(self.s, self.m, end=FIRST_REPORT)

    def _archive(self, count, revision=None):
        import numpy as np

        from replay.swing_data import prior

        m = demo()
        m.mode = "paper"
        m.dates = m.dates[: self.t + count]
        h = m.stocks["NVLE"]
        if revision:
            getattr(h, revision)[self.t] *= 1.07
        h.turnover = prior(h.close * h.volume, 20, np.median)
        return m

    def test_rolling_public_archive_can_only_carry_forward_original_volumes(self):
        cfg = replace(self.cfg, csv=None)
        expected = self._archive(2)
        with (
            patch("tradedesk.feeds.refresh", return_value=cfg.root / "seed"),
            patch(
                "tradedesk.feeds.archive",
                side_effect=[self._archive(1), self._archive(2, "volume"), self._archive(2, "volume")],
            ),
        ):
            daily(cfg, refresh=True, now=EARLY)
            second = daily(cfg, refresh=True, now=LATE)
            repeated = daily(cfg, refresh=True, now=LATE)
        with self.s.transaction(write=False) as db:
            digests = [r[0] for r in db.execute("SELECT digest FROM days ORDER BY day")]
        self.assertEqual(digests, [expected.fingerprint(i) for i in [self.t, self.t + 1]])
        self.assertEqual(second["days"], repeated["days"])
        self.assertIn("volume", second["days"][-1]["source"].lower())

    def test_rolling_public_price_or_same_session_change_still_blocks(self):
        cfg = replace(self.cfg, csv=None)
        with (
            patch("tradedesk.feeds.refresh", return_value=cfg.root / "seed"),
            patch(
                "tradedesk.feeds.archive",
                side_effect=[
                    self._archive(1),
                    self._archive(1, "volume"),
                    self._archive(2, "close"),
                    self._archive(2, "high"),
                ],
            ),
        ):
            daily(cfg, refresh=True, now=EARLY)
            for now in [EARLY, LATE, LATE]:
                with self.assertRaisesRegex(ValueError, "changed"):
                    daily(cfg, refresh=True, now=now)
        with self.s.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM days").fetchone()[0], 1)
