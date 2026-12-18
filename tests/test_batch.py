"""End-to-end one-shot checks against a disposable state directory."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tradedesk.batch import Options, briefing, daily, publish


class BatchTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        target = Path(tmp.name)
        self.cfg = Options("demo", target / "state", target / "out")

    def test_demo_is_offline_deterministic_and_exportable(self):
        with patch("tradedesk.feeds.urlopen", side_effect=AssertionError("network")):
            first = daily(self.cfg)
            publish(self.cfg, first)
            original = (self.cfg.output / "morning.md").read_bytes()
            second = daily(self.cfg)
            publish(self.cfg, second)
        self.assertEqual(first, second)
        self.assertEqual(original, (self.cfg.output / "morning.md").read_bytes())
        self.assertIn(b"Fictional", original)
        self.assertIn(b"2026-12-16", original)
        self.assertIn(b"Hold", original)
        self.assertEqual(len(list((self.cfg.output / "briefs").glob("*.md"))), 1)
        self.assertEqual(json.loads((self.cfg.output / "summary.json").read_text())["mode"], "demo")
        self.assertEqual(
            (self.cfg.output / "TradeDesk-Interview.html").read_bytes(),
            (self.cfg.output / "index.html").read_bytes(),
        )

    def test_export_clarifies_unavailable_entries(self):
        value = daily(self.cfg)
        value.update(stale=True, mode="paper", expected="2026-12-17")
        value["days"] = [next(d for d in value["days"] if d["orders"])]
        text = briefing(value)
        self.assertIn("2026-12-17", text)
        self.assertIn("Stale", text)
        self.assertNotIn("| Buy |", text)

    def test_phone_summary_identifies_simulation_and_withholds_stale_signals(self):
        from tradedesk.batch import note

        report = daily(self.cfg)
        message = (self.cfg.output / "morning.txt").read_text()
        self.assertEqual(message, note(report))
        self.assertIn("Fictional", message)
        self.assertIn("2026-12-16", message)
        self.assertLess(len(message), 600)
        entry = next(d for d in report["days"] if d["orders"])
        report["days"] = [entry]
        self.assertIn(f"Paper Buy · {entry['orders'][0]['symbol']}", note(report))
        report.update(mode="paper", stale=True, expected="2026-12-17")
        delayed = note(report)
        self.assertIn("Delayed", delayed)
        self.assertIn("2026-12-17", delayed)
        self.assertNotIn("Buy", delayed)
        self.assertIn("Watchlist", delayed)

    def test_failed_write_does_not_publish_a_partial_brief(self):
        from tradedesk.batch import atomic

        report = daily(self.cfg)
        baseline = {p: p.read_bytes() for p in self.cfg.output.rglob("*") if p.is_file()}
        report["days"] = [report["days"][0]]

        def write(path, text):
            if path.name == "index.html":
                raise OSError("cannot publish")
            atomic(path, text)

        with patch("tradedesk.batch.atomic", side_effect=write), self.assertRaises(OSError):
            publish(self.cfg, report)
        latest = {p: p.read_bytes() for p in self.cfg.output.rglob("*") if p.is_file()}
        self.assertEqual(list(baseline), list(latest))
        self.assertTrue(all(baseline[p] == latest[p] for p in baseline))

    def test_cli_demo_has_no_data_or_network_dependency(self):
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "tradedesk",
            "batch",
            "--demo",
            "--state",
            str(self.cfg.root),
            "--output",
            str(self.cfg.output),
        ]
        job = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        self.assertEqual(job.returncode, 0, job.stderr)
        self.assertTrue((self.cfg.output / "morning.md").exists())
        invalid = subprocess.run(cmd + ["--refresh"], text=True, capture_output=True, timeout=10)
        self.assertNotEqual(invalid.returncode, 0)

    def test_paper_cannot_replace_an_interview_export(self):
        report = daily(self.cfg)
        publish(self.cfg, report)
        original = (self.cfg.output / "index.html").read_bytes()
        with self.assertRaisesRegex(ValueError, "separate"):
            publish(Options("paper", self.cfg.root, self.cfg.output), report | {"mode": "paper"})
        self.assertEqual((self.cfg.output / "index.html").read_bytes(), original)

    def test_research_command_is_independent_of_market_refresh(self):
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "tradedesk",
            "research",
            "--trials",
            "0",
            "--state",
            str(self.cfg.root),
            "--output",
            str(self.cfg.output),
        ]
        job = subprocess.run(cmd, text=True, capture_output=True, timeout=15)
        self.assertEqual(job.returncode, 0, job.stderr)
        self.assertIn("queued", job.stdout)
        self.assertFalse((self.cfg.output / "morning.md").exists())

    def test_opening_service_does_not_spend_a_research_slot(self):
        from tradedesk.__main__ import main

        report = {
            "days": [dict(date="2026-10-01", nav=10000, orders=[])],
            "stale": False,
            "warnings": [],
        }
        with (
            patch("sys.argv", ["tradedesk", "serve", "--open"]),
            patch("tradedesk.__main__.daily", return_value=report) as batch,
            patch("tradedesk.server.serve"),
            patch("builtins.print"),
        ):
            main()
        self.assertEqual(batch.call_args.kwargs["trials"], 0)
