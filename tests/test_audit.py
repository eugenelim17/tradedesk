"""The read-only audit must catch errors even when SQLite itself is healthy."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tradedesk.audit import audit
from tradedesk.batch import Options, daily


class AuditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        cls.cfg = Options("demo", root / "state", root / "reports")
        cls.report = daily(cls.cfg)
        cls.db = cls.cfg.root / "lab.sqlite3"

    def test_audit_is_reproducible_offline_and_read_only(self):
        before = self.db.read_bytes()
        with patch("tradedesk.feeds.urlopen", side_effect=AssertionError("Network")):
            first = audit(self.cfg)
            second = audit(self.cfg)
        self.assertEqual(first, second)
        self.assertEqual(first["sessions"], 55)
        self.assertEqual(first["fills"], 25)
        self.assertEqual(first["orders"], 15)
        self.assertAlmostEqual(first["fees"], 22.10414)
        self.assertEqual(first["nav"], self.report["days"][-1]["nav"])
        self.assertEqual(self.db.read_bytes(), before)

    def test_detects_corruption_between_two_valid_closes(self):
        for field, match in [("cash", "cash"), ("fills", "fill"), ("orders", "order")]:
            with self.subTest(field=field), TemporaryDirectory() as tmp:
                db = Path(tmp) / "lab.sqlite3"
                db.write_bytes(self.db.read_bytes())
                with closing(sqlite3.connect(db)) as conn, conn:
                    rows = conn.execute("SELECT day,payload FROM days ORDER BY day").fetchall()
                    day, raw = rows[0 if field == "orders" else 1]
                    payload = json.loads(raw)
                    if field == "cash":
                        payload["cash"] += 0.01
                    else:
                        payload[field].append(payload[field][0])
                    conn.execute("UPDATE days SET payload=? WHERE day=?", (json.dumps(payload), day))
                with self.assertRaisesRegex(ValueError, match):
                    audit(Options("demo", Path(tmp), self.cfg.output))

    def test_detects_out_of_sync_reports(self):
        with TemporaryDirectory() as root:
            cfg = Options("demo", self.cfg.root, Path(root))
            report = json.loads((self.cfg.output / "summary.json").read_text())
            report["latest"]["nav"] += 1
            (cfg.output / "summary.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "report"):
                audit(cfg)

    def test_unknown_book_is_not_created(self):
        with TemporaryDirectory() as root:
            cfg = Options("paper", Path(root) / "none", Path(root) / "out")
            with self.assertRaisesRegex(ValueError, "book"):
                audit(cfg)
            self.assertFalse(cfg.root.exists())
