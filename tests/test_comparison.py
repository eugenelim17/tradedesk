import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from tradedesk import book, comparison
from tradedesk.calendar import NY
from tradedesk.market import FIRST_REPORT, demo
from tradedesk.store import Store


class ForwardComparisonTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))

    def test_independent_fills_and_ledger_retry(self):
        m = demo()
        book.build(self.store, m)
        original = book.view(self.store, "demo")
        comparison.record(self.store, m)
        before = comparison.view(self.store, "demo")
        self.assertEqual(before["sessions"], len(original["days"]))
        self.assertEqual(before["candidate"], "Lab-downside")
        self.assertGreater(before["entries"], 5)
        self.assertEqual(before["series"][-1][1], original["days"][-1]["nav"])
        self.assertNotEqual(before["series"][-1][2], original["days"][-1]["nav"])
        comparison.record(self.store, m)
        self.assertEqual(before, comparison.view(self.store, "demo"))
        self.assertEqual(book.view(self.store, "demo"), original)

    def test_no_enrollment_on_stale_or_prior_dates(self):
        m = demo()
        m.mode = "paper"
        now = datetime(2026, 12, 21, 6, tzinfo=NY)
        book.build(self.store, m, now=now)
        comparison.record(self.store, m, now=now)
        self.assertFalse(comparison.view(self.store, "paper")["series"])

    def test_no_future_prices_in_earlier_companion_book(self):
        m = demo()
        book.build(self.store, m, end=date(2026, 10, 30))
        comparison.record(self.store, m)
        first = comparison.view(self.store, "demo")
        self.assertEqual(first["series"][-1][0], "2026-10-30")
        book.build(self.store, m)
        comparison.record(self.store, m)
        full = comparison.view(self.store, "demo")
        self.assertEqual(first["series"], full["series"][: first["sessions"]])
        self.assertEqual(full["series"][0], [str(FIRST_REPORT), 10000.0, 10000.0])
