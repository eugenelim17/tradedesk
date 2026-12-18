"""Loopback application. Exits after inactivity and never exposes a broker route."""

import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from uuid import uuid4

from .batch import daily, republish, snapshot
from .research import run_one
from .store import Store, encode
from .views import document


class Application:
    def __init__(self, cfg, report):
        self.cfg = cfg
        self.token = secrets.token_urlsafe(32)
        self.authority = None
        self.guard = threading.Lock()
        self.last = time.monotonic()
        self.cache(report)

    def cache(self, report):
        self.report = report
        can_refresh = self.cfg.mode == "paper" and not (
            self.cfg.fixed or self.cfg.csv or self.cfg.massive
        )
        self.html = document(report, self.token, can_refresh)

    def handle(self, method, path, headers):
        json_type = "application/json"
        if headers.get("Host") != self.authority:
            return 403, json_type, "{}"
        if method == "GET" and path == "/":
            self.last = time.monotonic()
            return 200, "text/html", self.html
        if method != "POST" or path not in {"/api/next", "/api/refresh"}:
            return 404, json_type, "{}"
        if (
            self.cfg.mode == "demo"
            or headers.get("Origin") != "http://" + self.authority
            or not secrets.compare_digest(headers.get("X-TradeDesk", ""), self.token)
        ):
            return 403, json_type, "{}"
        if not self.guard.acquire(False):
            return 409, json_type, encode({"error": "A batch is running. Let it finish first."})
        self.last = time.monotonic()
        try:
            if path == "/api/refresh":
                if self.cfg.csv or self.cfg.massive or self.cfg.fixed:
                    return 403, json_type, "{}"
                report = daily(self.cfg, refresh=True)
            else:
                if not self.report["lab"]["available"]:
                    return 409, json_type, encode({"error": "The frozen research files are missing."})
                result = run_one(Store(self.cfg.root), "interactive/" + uuid4().hex)
                if not result:
                    self.cache(snapshot(self.cfg))
                    return (
                        409,
                        json_type,
                        encode({"error": "Queue busy, empty or at today's trial limit."}),
                    )
                report = republish(self.cfg)
            self.cache(report)
            return 200, json_type, encode({"date": report["days"][-1]["date"]})
        except Exception as exc:
            # Never substitute a partial day's feed for the last published report.
            try:
                self.cache(snapshot(self.cfg) | {"warnings": [str(exc)]})
            except Exception:
                pass
            return 409, json_type, encode({"error": str(exc)[:260]})
        finally:
            self.last = time.monotonic()
            self.guard.release()


class LoopbackServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer also calls getfqdn(), which can wait on an unavailable DNS resolver.
        if self.server_address[0] != "127.0.0.1":
            raise ValueError("TradeDesk only supports loopback")
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, kind, text = self.server.app.handle(self.command, self.path, self.headers)
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


def serve(cfg, report, port, open_browser=False, idle=1800):
    app = Application(cfg, report)
    with LoopbackServer(("127.0.0.1", port), Handler) as server:
        server.app = app
        server.timeout = 1
        app.authority = "127.0.0.1:" + str(server.server_port)
        url = "http://" + app.authority + "/"
        print(url, "· Ctrl+C to stop", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            while app.guard.locked() or time.monotonic() - app.last < idle:
                server.handle_request()
        except KeyboardInterrupt:
            pass
