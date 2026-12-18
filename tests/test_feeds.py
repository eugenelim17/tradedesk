import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tradedesk.calendar import sessions
from tradedesk.feeds import CAPS, FILES, RELEASE, archive, csv_market, manifest, refresh
from tradedesk.market import FIRST_REPORT, START, screen


class FeedTests(unittest.TestCase):
    def test_archive_rejects_contradictory_or_zero_volume_benchmark(self):
        import duckdb

        from tradedesk.feeds import _benchmark

        with duckdb.connect() as db:
            db.execute(
                "CREATE TABLE prices AS SELECT * FROM (VALUES ('VTI', DATE '2026-12-17', 350.,351.,349.,352.,50000.,0.,0.),('SPY',DATE '2026-12-17',600.,605.,590.,601.,50000.,0.,0.)) AS x(ticker,date,open,high,low,close,volume,dividends,stock_splits)"
            )
            with self.assertRaisesRegex(ValueError, "benchmark"):
                _benchmark(db)
            db.execute("UPDATE prices SET close=350,volume=0 WHERE ticker='VTI'")
            with self.assertRaisesRegex(ValueError, "benchmark"):
                _benchmark(db)
            db.execute("UPDATE prices SET volume=10000 WHERE ticker='VTI'")
            _, index = _benchmark(db)
            self.assertEqual(index.close[-1], 350)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "prices.csv"
        with self.path.open("w") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                "date,symbol,issuer,name,sector,size,type,open,high,low,close,volume,split,dividend".split(
                    ","
                )
            )
            for i, day in enumerate(sessions(START, FIRST_REPORT)):
                for sym, price, vol in [
                    ("VTI", 100, 1e7),
                    ("SMALL", 23, 8e5),
                    ("TINY", 3, 1e7),
                    ("THIN", 23, 10),
                    ("FUND", 55, 8e6),
                ]:
                    writer.writerow(
                        [
                            day,
                            sym,
                            sym,
                            sym + " Test",
                            "Utilities",
                            "Small",
                            "fund" if sym in {"VTI", "FUND"} else "common",
                            price,
                            price + 1,
                            price - 1,
                            price + 0.1 * (i % 3),
                            vol,
                            1,
                            0,
                        ]
                    )

    def test_liquid_small_caps_in_penny_thin_funds_out(self):
        m = csv_market(self.path)
        rows = screen(m, len(m.dates) - 1)
        self.assertEqual([r["symbol"] for r in rows if r["eligible"]], ["SMALL"])
        self.assertEqual(rows[0]["size"], "Small")
        self.assertNotIn("FUND", m.stocks)

    def test_missing_benchmark_or_duplicate_rejected(self):
        lines = self.path.read_text().splitlines()
        self.path.write_text("\n".join(lines + [lines[-2]]))
        with self.assertRaisesRegex(ValueError, "uplicate"):
            csv_market(self.path)
        self.path.write_text("\n".join(lines[:1] + lines[2:]))
        with self.assertRaisesRegex(ValueError, "VTI|session"):
            csv_market(self.path)

    def test_unverified_download_refused(self):
        with self.assertRaises(ValueError):
            manifest({"assets": [{"name": "prices.parquet", "size": 20}]})
        root = self.path.parent
        (root / "receipt.json").write_text("{}")
        with self.assertRaises(ValueError):
            archive(root)

    def test_small_cache_keeps_just_the_paper_period_and_original_receipt(self):
        import duckdb

        from tradedesk.feeds import LABEL_FILE, _check, _compact, digest, seal

        root = self.path.parent
        with duckdb.connect() as db:
            db.sql("""SELECT date '2025-06-30'+i::integer AS date, 'VTI' AS ticker, 100 AS open,101 AS high,
                   99 AS low,100 AS close,1000 AS volume,0 AS dividends,0 AS stock_splits,'yahoo' AS source
                   FROM range(3) t(i)""").to_parquet(str(root / "prices.parquet"))
        (root / "membership_intervals.parquet").write_bytes(b"members")
        (root / LABEL_FILE).write_bytes(b"companies")
        (root / "verification_report.txt").write_text("PASS 12 FAIL 0 WARN 0")
        receipt = {
            key: dict(
                size=(root / key).stat().st_size, digest=digest(root / key), updated_at="2026-12-18"
            )
            for key in CAPS
        }
        seal(root, receipt)
        path = _compact(root, receipt)
        _check(path, json.loads((path / "receipt.json").read_text()))
        self.assertEqual(json.loads((path / "publisher.json").read_text()), receipt)
        with duckdb.connect() as db:
            table = db.read_parquet(str(path / "prices.parquet"))
            self.assertEqual(table.aggregate("count(*), min(date)").fetchone(), (2, START))
        (path / "prices.parquet").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Corrupt"):
            _check(path, json.loads((path / "receipt.json").read_text()))

    def test_matching_incoming_release_is_not_downloaded_twice(self):
        root = self.path.parent
        target = root / "incoming"
        target.mkdir()
        release = {
            "assets": [
                dict(
                    name=name,
                    browser_download_url=FILES + name,
                    size=20,
                    updated_at="2026-12-18",
                    digest="sha256:" + "a" * 64,
                )
                for name in CAPS
            ]
        }
        (target / "receipt.json").write_text(json.dumps(manifest(release)))

        def network(url, cap, file):
            self.assertEqual(url, RELEASE)
            file.write(json.dumps(release).encode())

        with patch("tradedesk.feeds._download", side_effect=network):
            self.assertEqual(refresh(root), target)

    def test_a_future_listing_cannot_rewrite_the_preceding_calendar(self):
        before = csv_market(self.path)
        cutoff = len(before.dates) - 1
        with self.path.open("a") as stream:
            stream.write("2026-10-01,VTI,VTI,VTI Test,Utilities,Small,fund,100,101,99,100,300000,1,0\n")
            stream.write("2026-10-01,IPO,ipo,IPO Stock,Utilities,Small,common,45,46,44,45,300000,1,0\n")
        after = csv_market(self.path)
        self.assertEqual(before.fingerprint(cutoff), after.fingerprint(cutoff))
        self.assertEqual(screen(before, cutoff), screen(after, cutoff))
