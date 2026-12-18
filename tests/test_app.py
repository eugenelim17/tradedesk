import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from tradedesk.batch import Options, daily, publish
from tradedesk.server import Application
from tradedesk.views import document, packed


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        target = Path(cls.temp.name)
        cls.cfg = Options("demo", target / "state", target / "out")
        cls.report = daily(cls.cfg)

    def test_static_app_escapes_script_data_and_contains_no_private_results(self):
        payload = self.report | {"warnings": ["</script><img onerror='bad'>"]}
        html = document(payload)
        self.assertIn("Morning brief", html)
        self.assertNotIn("</script><img", html)
        self.assertNotIn("/Users/", html)
        self.assertNotIn("BRK-B", html)
        self.assertNotIn("Original screen", html)
        self.assertNotIn("https://", html)
        self.assertEqual(html.count("<script"), 2)
        publish(self.cfg, self.report)
        self.assertEqual((self.cfg.output / "index.html").read_text(), document(self.report))

    def test_compressed_rank_history_preserves_identity_price_and_reason(self):
        data = packed(self.report)
        for day, packed_day in zip(self.report["days"], data["days"], strict=True):
            for row, short in zip(day["ranks"], packed_day["ranks"], strict=True):
                self.assertEqual(data["assets"][short[0]][0], row["symbol"])
                self.assertEqual(short[1], row["price"])
                self.assertEqual(data["messages"][short[-1]], row["reason"])

    def test_full_account_costs_and_peak_survive_chart_truncation(self):
        first = self.report["days"][0]
        long = [first | dict(nav=12500.0, costs=40.0)] + [first | dict(nav=11900.0, costs=0.5)] * 127
        packed_days = packed(self.report | dict(days=long))["days"]
        self.assertEqual(len(packed_days), 126)
        self.assertEqual(packed_days[0]["peak"], 12500.0)
        self.assertEqual(packed_days[0]["costsToDate"], 41.0)
        self.assertEqual(packed_days[-1]["costsToDate"], 103.5)
        self.assertNotIn("peak", first)

    def test_local_routes_reject_other_origins_hosts_and_unknown_commands(self):
        app = Application(self.cfg, self.report)
        app.authority = "127.0.0.1:9427"
        headers = {"Host": app.authority, "Origin": "http://" + app.authority, "X-TradeDesk": app.token}
        self.assertEqual(app.handle("GET", "/", headers)[0], 200)
        self.assertEqual(app.handle("GET", "/", {"Host": "example.com"})[0], 403)
        self.assertEqual(app.handle("GET", "/../data", headers)[0], 404)
        self.assertEqual(app.handle("POST", "/api/next", {"Host": app.authority})[0], 403)
        self.assertEqual(app.handle("POST", "/api/next", headers | {"Origin": "null"})[0], 403)
        self.assertEqual(app.handle("POST", "/api/trade", headers)[0], 404)
        self.assertEqual(app.handle("POST", "/api/refresh", headers)[0], 403)
        self.assertNotIn(app.token, document(self.report))

    def test_offline_start_does_not_wait_for_reverse_dns(self):
        from tradedesk.server import LoopbackServer

        stub = SimpleNamespace(server_address=("127.0.0.1", 7000))
        with (
            patch("socketserver.TCPServer.server_bind"),
            patch("socket.getfqdn", side_effect=AssertionError),
        ):
            LoopbackServer.server_bind(stub)
        self.assertEqual(stub.server_name, "127.0.0.1")
        self.assertEqual(stub.server_port, 7000)
