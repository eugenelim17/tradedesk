"""One unit of work must stay bounded, reproducible and separate from paper."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from tradedesk.book import build, view
from tradedesk.calendar import NY
from tradedesk.market import BASELINE, demo
from tradedesk.research import (
    IDEAS,
    MAX_TRIALS,
    Proposal,
    claim,
    complete,
    overview,
    run_one,
    simulated,
)
from tradedesk.store import Store

NOW = datetime(2026, 12, 18, 6, 30, tzinfo=NY)


class LabTest(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(Path(root.name))

    def test_registration_precedes_scoring_and_cannot_write_paper(self):
        build(self.store, demo())
        before = view(self.store, "demo")
        seen = []

        def scoring(idea):
            locked = overview(self.store, now=NOW)
            self.assertEqual(locked["runs"][0]["status"], "Running")
            self.assertEqual(locked["runs"][0]["key"], idea.key)
            self.assertEqual(locked["runs"][0]["period"], "2015–2024")
            seen.append(idea.key)
            return {"key": idea.key, "passed": False, "reasons": ["risk"]}

        run_one(self.store, "scheduled", now=NOW, evaluate=scoring)
        run_one(self.store, "scheduled", now=NOW, evaluate=scoring)
        self.assertEqual(seen, [IDEAS[0].key])
        self.assertEqual(overview(self.store, now=NOW)["runs"][0]["status"], "Rejected")
        self.assertEqual(before, view(self.store, "demo"))

    def test_competing_workers_can_claim_the_same_slot_only_once(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: claim(self.store, "morning", NOW), range(8)))
        self.assertEqual(sum(bool(x) for x in results), 1)
        self.assertIsNone(claim(self.store, "second", NOW))
        self.assertEqual(overview(self.store, now=NOW)["remaining"], len(IDEAS) - 1)

    def test_crash_timeout_and_attempt_limits(self):
        first = claim(self.store, "crashed", NOW)
        later = NOW + timedelta(hours=1)
        second = claim(self.store, "restart", later)
        self.assertNotEqual(first.idea.key, second.idea.key)
        with self.assertRaisesRegex(ValueError, "lease"):
            complete(self.store, first, now=later, result={"key": first.idea.key, "passed": True})
        complete(self.store, second, now=later, error="incomplete")
        for i in range(MAX_TRIALS - 2):
            active = claim(self.store, str(i), later)
            self.assertIsNotNone(active)
            complete(self.store, active, now=later, error="no data")
        self.assertIsNone(claim(self.store, "past-limit", later))
        status = overview(self.store, now=later)
        self.assertEqual(len(status["runs"]), MAX_TRIALS)
        self.assertTrue(all(r["status"] == "Failed" for r in status["runs"]))
        self.assertIsNotNone(claim(self.store, "next-day", later + timedelta(days=1)))

    def test_failures_remain_visible_and_later_work_can_run(self):
        def broken(_):
            raise ValueError("Missing 2019 close")

        with self.assertRaisesRegex(ValueError, "Missing"):
            run_one(self.store, "x", now=NOW, evaluate=broken)
        self.assertEqual(overview(self.store, now=NOW)["runs"][0]["error"], "Missing 2019 close")
        self.assertIsNone(claim(self.store, "x", NOW))
        self.assertIsNotNone(claim(self.store, "y", NOW))

    def test_demo_never_imports_or_writes_private_history(self):
        before = overview(self.store, now=NOW, include_prior=False)
        result = simulated()
        self.assertEqual(result["baseline"], BASELINE)
        self.assertGreaterEqual(len(result["runs"]), 3)
        for trial in result["runs"]:
            self.assertIn("stress", trial)
            self.assertLessEqual(trial["stress"], trial["growth"] + 0.00001)
            self.assertEqual(trial["status"], "Simulation")
            self.assertIn("2026", trial["period"])
        self.assertEqual(before, overview(self.store, now=NOW, include_prior=False))
        json.dumps(result, allow_nan=False)

    def test_unrecognized_or_redundant_rules_do_not_run(self):
        with self.assertRaises(ValueError):
            Proposal("made up", "anything", "?", "arbitrary-code", True)
        self.assertEqual(len({p.key for p in IDEAS}), len(IDEAS))
        self.assertNotIn(BASELINE, {p.key for p in IDEAS})

    def test_acquisition_prices_both_tradable_legs_and_cash(self):
        from tradedesk.events import supplement

        market = SimpleNamespace(
            dates=[date(2019, 11, 21)],
            events={},
            stocks={
                "CELG": SimpleNamespace(opening=[float("nan")]),
                "BMY": SimpleNamespace(opening=[57.13]),
            },
        )
        supplement(market)
        event = market.events[0, "CELG"]
        self.assertEqual(event["cash"], 50)
        self.assertAlmostEqual(event["successor_open"] * event["ratio"], 59.43)
        market.stocks["CELG"].opening[0] = 99
        with self.assertRaisesRegex(ValueError, "conflict"):
            supplement(market)

    def test_successor_stock_and_cash_survive_index_removal(self):
        from tradedesk.events import supplement

        market = SimpleNamespace(
            dates=[date(2021, 5, 14)],
            events={},
            stocks={
                "FLIR": SimpleNamespace(opening=[float("nan")]),
                "TDY": SimpleNamespace(opening=[410.0]),
            },
        )
        supplement(market)
        record = market.events[0, "FLIR"]
        self.assertEqual((record["successor"], record["ratio"], record["cash"]), ("TDY", 0.0718, 28))

    def test_external_successor_uses_trade_date_and_cash_leg(self):
        from tradedesk.events import supplement

        market = SimpleNamespace(
            dates=[date(2015, 7, 6), date(2017, 7, 25)],
            events={},
            stocks={
                sym: SimpleNamespace(opening=[float("nan")] * 2) for sym in ("KRFT-201507", "RAI-201707")
            },
        )
        supplement(market)
        event = market.events[1, "RAI-201707"]
        self.assertAlmostEqual(
            event["cash"] + event["ratio"] * event["successor_open"], 29.44 + 0.526 * 69.17
        )
        self.assertEqual(market.events[0, "KRFT-201507"]["cash"], 16.50)

    def test_all_cash_delisting_queues_an_unfinished_rule_for_next_batch(self):
        from tradedesk.events import supplement

        market = SimpleNamespace(
            dates=[date(2015, 3, 12)],
            events={},
            stocks={"PETM-201503": SimpleNamespace(opening=[float("nan")])},
        )
        supplement(market)
        event = market.events[0, "PETM-201503"]
        self.assertEqual((event["cash"], event["successor"]), (83.0, ""))
        with patch("tradedesk.events.REPAIRS", set()):
            lease = claim(self.store, "today", NOW)
        complete(
            self.store,
            lease,
            now=NOW,
            result={
                "key": lease.idea.key,
                "passed": False,
                "reasons": ["missing observations"],
                "growth": None,
                "gaps": ["2015-03-12 PETM-201503 missing or unusable bar"],
            },
        )
        self.assertEqual(overview(self.store, now=NOW)["repair"], lease.idea.key)
        fixed = claim(self.store, "tomorrow", NOW + timedelta(days=1))
        self.assertEqual(fixed.idea.key, lease.idea.key)
        self.assertNotEqual(fixed.fingerprint, lease.fingerprint)
        self.assertIsNone(overview(self.store, now=NOW + timedelta(days=1))["repair"])

    def test_unresolved_experiment_can_retry_once_without_hiding_the_original(self):
        lease = claim(self.store, "before", NOW)
        complete(
            self.store,
            lease,
            now=NOW,
            result={
                "key": lease.idea.key,
                "passed": False,
                "reasons": ["missing observations"],
                "growth": None,
            },
        )
        self.assertEqual(overview(self.store, now=NOW)["runs"][0]["status"], "Incomplete")
        rerun = claim(self.store, "repaired", NOW, retry=lease.idea.key)
        complete(
            self.store,
            rerun,
            now=NOW,
            result={"key": lease.idea.key, "passed": False, "reasons": ["risk"], "growth": 0.1},
        )
        self.assertIsNone(claim(self.store, "again", NOW, retry=lease.idea.key))
        self.assertEqual(len(overview(self.store, now=NOW)["runs"]), 2)

    def test_unchanged_automatic_repair_cannot_consume_a_slot(self):
        lease = claim(self.store, "today", NOW)
        complete(
            self.store,
            lease,
            now=NOW,
            result={
                "key": lease.idea.key,
                "passed": False,
                "reasons": ["missing observations"],
                "gaps": ["2015-03-12 PETM-201503 missing or unusable bar"],
            },
        )
        self.assertIsNone(overview(self.store, now=NOW)["repair"])
        next_lease = claim(self.store, "other", NOW)
        self.assertNotEqual(lease.idea.key, next_lease.idea.key)

    def test_completion_at_lease_expiry_fails_without_another_worker(self):
        lease = claim(self.store, "solo", NOW)
        with self.assertRaisesRegex(ValueError, "lease"):
            complete(
                self.store,
                lease,
                now=NOW + timedelta(minutes=30),
                result={"key": lease.idea.key, "passed": True},
            )
        with self.store.transaction(write=False) as db:
            row = db.execute("SELECT status, error, result FROM trials").fetchone()
        self.assertEqual(row["status"], "Failed")
        self.assertIn("timed out", row["error"])
        self.assertIsNone(row["result"])

    def test_incomplete_folds_do_not_become_scored_with_a_valid_continuous_return(self):
        from tradedesk.results import result_status

        self.assertEqual(
            result_status({"growth": 0.12, "reasons": ["incomplete folds"], "passed": False}),
            "Incomplete",
        )
        self.assertEqual(
            result_status({"growth": 0.12, "reasons": ["risk"], "passed": False}), "Rejected"
        )
