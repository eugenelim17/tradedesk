"""Regression checks for the optional historical swing screen."""

import importlib.util
import unittest
from collections import Counter
from datetime import date, timedelta

AVAILABLE = all(importlib.util.find_spec(p) for p in ("numpy", "duckdb"))
if AVAILABLE:
    import numpy as np

    from replay.swing import Account, allocate, passive, simulate
    from replay.swing_data import History, Market, Signal, indicators
    from replay.swing_monthly import Monthly
    from replay.swing_screen import statistics


@unittest.skipUnless(AVAILABLE, "The private history screen uses NumPy and DuckDB")
class SwingCases(unittest.TestCase):
    def setUp(self):
        self.dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(15)]
        stock = History(np.full(15, 100.), np.full(15, 100.), np.ones(15), np.zeros(15),
                        np.full(15, 5e6))
        self.stock = stock
        self.signals = {"B": [[] for _ in self.dates], "P": [[] for _ in self.dates]}
        self.signals["B"][0].append(Signal("S", "issuer", "sector", .02, True))
        self.market = Market(self.dates, {"S": stock}, self.signals, stock, {}, Counter())

    def test_windows_and_split(self):
        prices = np.r_[np.full(60, 100.), 51., 500.]
        ratio = np.ones(62)
        ratio[60] = 2.
        volume = np.r_[np.full(60, 100.), 300., 0.]
        _, gain, _, trend, heavy = indicators(prices, prices, volume, ratio)
        self.assertAlmostEqual(gain[60], .02)
        self.assertTrue(trend[60])
        self.assertTrue(heavy[60])
        self.assertAlmostEqual(gain[59], 0.)

    def test_open_cannot_resize_and_stress_can_cancel(self):
        self.stock.opening[1] = 102.85
        self.assertEqual(allocate(self.market, 0, "B5", Account())[0].quantity, 9)
        self.assertEqual(simulate(self.market, "B5", 1, 6, 10).events["entries"], 1)
        self.assertEqual(simulate(self.market, "B5", 1, 6, 20).events["gap_cancel"], 1)
        self.stock.opening[1] = 90
        self.assertEqual(simulate(self.market, "B5", 1, 6, 10).fills[0][4], 9)

    def test_pilot_paths_with_equal_closes(self):
        self.stock.close[5] = 102.
        for opening, net in [(102., -1.836), (100., 16.182)]:
            self.stock.opening[1] = opening
            run = simulate(self.market, "B5", 1, 6, 10)
            self.assertAlmostEqual(run.navs[-1], 10000. + net)
            self.assertEqual(run.fills[-1][0], str(self.dates[5]))
            self.assertEqual(run.events["closed"], 1)
            self.assertGreater(run.daily[-1]["unsettled"], 0)

    def test_gap_loss_and_pause_across_fold(self):
        self.stock.close[1] = 94.
        self.stock.opening[2] = 5.
        run = simulate(self.market, "B5", 1, 4, 10)
        self.assertEqual(run.fills[1][3:6], ("stop", 9., 5.))
        self.assertEqual(run.pause, str(self.dates[2]))
        self.signals["B"][5] = self.signals["B"][0]
        later = simulate(self.market, "B5", 6, 9, 10, peak=run.peak, wealth=run.wealth, pause=run.pause)
        self.assertEqual(later.fills, [])
        self.assertEqual(later.daily[-1]["drawdown"], run.daily[-1]["drawdown"])

    def test_split_and_dividend_eligibility(self):
        self.stock.dividend[1:3] = (2., 1.)
        self.stock.split[2] = 2.
        self.stock.opening[2:] = 50
        self.stock.close[2:] = 50
        run = simulate(self.market, "B5", 1, 7, 10)
        self.assertAlmostEqual(run.navs[-1], 10016.2)
        self.assertEqual(run.fills[-1][4], 18.)
        self.assertEqual(run.daily[-1]["income"], 18.)

    def test_sectors_and_issuer_deduplication(self):
        for i in range(8):
            ticker = f"S{i}"
            self.market.stocks[ticker] = self.stock
            self.signals["B"][0].append(Signal(ticker, "issuer" if not i else str(i), "sector", .01, True))
        orders = allocate(self.market, 0, "B5", Account())
        self.assertEqual([o.quantity for o in orders], [9, 9, 6])
        self.assertEqual(len({o.signal.issuer for o in orders}), 3)

    def test_missing_exit_is_inconclusive(self):
        self.stock.close[5] = np.nan
        run = simulate(self.market, "B5", 1, 7, 10)
        self.assertIn("2024-01-06 S", run.error)
        self.assertEqual(len(run.daily), 4)

    def test_vti_only_reinvests_after_payment(self):
        self.stock.dividend[1:3] = [2., 1.]
        self.market.payments[self.dates[2]] = self.dates[3]
        self.stock.close[3:] = 110.
        navs = passive(self.market, 1, 5, 0.)
        np.testing.assert_allclose(navs, [10000., 10000., 10100., 11100., 11110.])

    def test_halt_defers_closing_exit(self):
        self.market.events[5, "S"] = {"reason": "halt"}
        self.stock.opening[5] = np.nan
        self.stock.opening[6] = 96
        run = simulate(self.market, "B5", 1, 8, 10)
        self.assertEqual(run.fills[-1][0], str(self.dates[6]))
        self.assertEqual(run.fills[-1][5], 96.)
        self.assertEqual(run.events["closed"], 1)

    def test_cash_and_stock_deal(self):
        self.market.events[3, "S"] = {"reason": "acquisition", "cash": "80",
                                      "successor": "T", "ratio": ".25", "successor_open": 100}
        self.stock.opening[3] = np.nan
        self.stock.close[3] = np.nan
        run = simulate(self.market, "B5", 1, 8, 10)
        self.assertEqual(run.events["closed"], 1)
        self.assertAlmostEqual(run.navs[-1], 10000 + 9 * (80 + 25 * .999 - 100.1))

    def test_identical_path_wins_no_windows_and_resamples_to_zero(self):
        nav = np.linspace(10000., 10500., 127)
        score = statistics([(nav, nav)] * 4)
        self.assertEqual(score["windows"], 256)
        self.assertEqual(score["window_wins"], 0)
        self.assertEqual(score["lower_20"], 0)
        self.assertEqual(score["lower_40"], 0)

    def test_monthly_rank_ignores_prices_after_cutoff(self):
        dates = [date(2014, 1, 1) + timedelta(days=i) for i in range(401)]
        rule = Monthly()
        prices = np.linspace(100., 150., len(dates))
        rule.set_calendar(dates, prices)
        t = min(rule.month_ends)
        valid = np.ones(len(dates), dtype=bool)
        labels = [("issuer", "sector")] * len(dates)
        def ranked():
            signals = {k: [[] for _ in dates] for k in rule.rules}
            rule.rank("X", labels, valid, valid, prices, prices, np.ones(len(dates)), signals)
            return [s for bucket in signals.values() for s in bucket[t]]
        before = ranked()
        self.assertTrue(before)
        prices[t+1:] *= .20
        self.assertEqual(before, ranked())
