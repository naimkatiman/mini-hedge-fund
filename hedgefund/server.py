"""HTTP server: the dashboard page, the state JSON API and a Server-Sent Events stream.

Standard library only. Built against the engine contract in docs/DESIGN.md:
``engine.snapshot()``, ``engine.subscribe()``, ``engine.unsubscribe(q)``, ``engine.reset()`` and
``engine.all_trades()`` (the full trade history for the CSV export).
"""

import csv
import io
import ipaddress
import json
import os
import queue
import socket
import socketserver
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

STATIC_DIR = Path(__file__).resolve().parent / "static"
PING_SECONDS = 15.0
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

HTML_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
}

CSV_COLUMNS = [
    "id", "time", "strategy", "symbol", "side", "qty", "price",
    "notional", "fee", "realized_pnl", "reason",
]


def to_json(data) -> bytes:
    """Serialize state compactly; NaN/Infinity become null so browsers can parse it."""
    try:
        text = json.dumps(data, separators=(",", ":"), allow_nan=False)
    except ValueError:
        text = json.dumps(_replace_non_finite(data), separators=(",", ":"))
    return text.encode("utf-8")


def _replace_non_finite(value):
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    if isinstance(value, dict):
        return {k: _replace_non_finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_replace_non_finite(v) for v in value]
    return value


def trades_to_csv(trades) -> bytes:
    """Render trade dicts (State JSON ``trades``) as CSV, oldest first, Excel-friendly BOM."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\r\n")
    writer.writeheader()
    for trade in reversed(list(trades or [])):
        writer.writerow({key: ("" if trade.get(key) is None else trade.get(key)) for key in CSV_COLUMNS})
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def resolve_static(name: str):
    """Return the file under static/ for ``name``, or None if missing or outside static/."""
    if not name or "\\" in name or "\x00" in name:
        return None
    candidate = (STATIC_DIR / name).resolve()
    try:
        candidate.relative_to(STATIC_DIR)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _hostname(netloc: str) -> str:
    """Hostname part of a Host header or URL netloc, lowercased, IPv6 brackets removed."""
    try:
        return (urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


def is_loopback_name(name: str) -> bool:
    return name in LOOPBACK_HOSTS or name.startswith("127.")


class DashboardHandler(BaseHTTPRequestHandler):
    """Routes requests to the engine. ``self.server.engine`` is set by :func:`serve`.

    Every request must name an allowed Host, which stops DNS-rebinding pages from reading or
    resetting the fund through a hostname that points at this machine.
    """

    server_version = "mini-hedge-fund"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # ----- routing -----

    def do_GET(self):
        if not self._host_allowed():
            self._send_error(HTTPStatus.FORBIDDEN, "Host not allowed")
            return
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._send_static("index.html")
        elif path == "/api/state":
            self._send_json(self.server.engine.snapshot())
        elif path == "/api/stream":
            self._stream()
        elif path == "/api/export.csv":
            self._send_csv()
        elif path == "/api/share-card.svg":
            self._send_card()
        elif path == "/api/lab":
            self._send_lab()
        elif path == "/healthz":
            self._send_json({"ok": True})
        elif path == "/favicon.ico":
            self._send_bytes(HTTPStatus.NO_CONTENT, b"", None)
        elif path.startswith("/static/"):
            self._send_static(path[len("/static/"):])
        else:
            self._send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self):
        self._drain_body()
        if not self._host_allowed():
            self._send_error(HTTPStatus.FORBIDDEN, "Host not allowed")
            return
        path = urlsplit(self.path).path
        if path != "/api/reset":
            self._send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        problem = self._reset_refusal()
        if problem:
            self._send_error(HTTPStatus.FORBIDDEN, problem)
            return
        self.server.engine.reset()
        self._send_json(self.server.engine.snapshot())

    # ----- request protection -----

    def _host_allowed(self) -> bool:
        """Loopback names always; on a network bind also IP literals and the bound name.

        A rebinding attack needs a hostname, so an IP-literal Host cannot be one.
        """
        name = _hostname(self.headers.get("Host", ""))
        if not name:
            return False
        if is_loopback_name(name):
            return True
        if self.server.loopback_only:
            return False
        if name == self.server.bound_host:
            return True
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True

    def _reset_refusal(self):
        """Explain why a reset request is refused, or return None when it is allowed."""
        if self.headers.get("X-MHF-Action", "").strip().lower() != "reset":
            return "Missing X-MHF-Action: reset header"
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if origin is not None:
            parts = urlsplit(origin)
            if parts.scheme not in ("http", "https") or parts.netloc.lower() != host.lower():
                return "Cross-origin reset refused"
        return None

    # ----- responses -----

    def _send_bytes(self, status, body: bytes, content_type, extra_headers=None):
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, data, status=HTTPStatus.OK):
        self._send_bytes(status, to_json(data), "application/json; charset=utf-8",
                         {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    def _send_error(self, status, message):
        self._send_json({"ok": False, "error": message}, status)

    def _send_static(self, name):
        file_path = resolve_static(name)
        if file_path is None:
            self._send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        content_type = STATIC_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
        headers = dict(HTML_SECURITY_HEADERS)
        headers["Cache-Control"] = "no-cache"
        self._send_bytes(HTTPStatus.OK, file_path.read_bytes(), content_type, headers)

    def _send_csv(self):
        trades = self.server.engine.all_trades()
        self._send_bytes(HTTPStatus.OK, trades_to_csv(trades), "text/csv; charset=utf-8", {
            "Content-Disposition": 'attachment; filename="mini-hedge-fund-trades.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        })

    def _send_lab(self):
        """GET /api/lab?robot=trend1d&fast=10&slow=40 (read-only); /api/lab alone lists the settings."""
        from urllib.parse import parse_qsl
        from .lab import LabError, settings_form
        query = dict(parse_qsl(urlsplit(self.path).query, keep_blank_values=False))
        robot = query.pop("robot", None)
        if not robot:
            self._send_json({"robots": settings_form()})
            return
        try:
            self._send_json(self.server.engine.lab(robot, query))
        except LabError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    def _send_card(self):
        from .sharecard import share_card_svg  # imported lazily, like the CSV path's csv work
        self._send_bytes(HTTPStatus.OK, share_card_svg(self.server.engine.snapshot()).encode("utf-8"),
                         "image/svg+xml", {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    def _drain_body(self):
        """Read and discard any request body so keep-alive connections stay in sync."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if 0 < length <= 65536:
            self.rfile.read(length)

    # ----- server-sent events -----

    def _stream(self):
        """Send the state now and on every engine tick, with a ping comment every 15 s."""
        engine = self.server.engine
        updates = engine.subscribe()
        self.close_connection = True
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 3000\n\n")
            self._write_event(engine.snapshot())
            while not self.server.stopping:
                try:
                    state = updates.get(timeout=self.server.ping_seconds)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self._write_event(state)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
            pass  # the browser went away; nothing to clean up beyond unsubscribing
        finally:
            engine.unsubscribe(updates)

    def _write_event(self, state):
        self.wfile.write(b"event: state\ndata: " + to_json(state) + b"\n\n")
        self.wfile.flush()

    def log_message(self, format, *args):  # noqa: A002 - signature defined by the base class
        """Keep the terminal quiet: the engine prints one tick line per poll instead."""


class DashboardServer(ThreadingHTTPServer):
    """Threaded server that knows its engine and can wake SSE threads on shutdown."""

    daemon_threads = True
    block_on_close = False
    # The page opens a burst of connections at once (icons, scripts, the SSE stream). The socketserver
    # default backlog of 5 drops some of them on Windows, which left icon wells empty on first paint.
    request_queue_size = 64
    # On Windows SO_REUSEADDR lets a second server bind a busy port; refuse so callers can move on.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, engine, ping_seconds=PING_SECONDS):
        self.engine = engine
        self.ping_seconds = ping_seconds
        self.stopping = False
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, DashboardHandler)
        self.bound_host = address[0].lower()
        self.loopback_only = is_loopback_name(self.bound_host)

    def server_bind(self):
        """Bind without HTTPServer's reverse-DNS lookup, which can stall for seconds on Windows."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        """A browser closing its connection mid-reply is routine; only report real failures."""
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)

    def shutdown(self):
        self.stopping = True
        super().shutdown()


def serve(engine, host="127.0.0.1", port=8765, ping_seconds=PING_SECONDS) -> DashboardServer:
    """Bind the dashboard server. The caller runs ``serve_forever()`` (usually in a thread)."""
    return DashboardServer((host, port), engine, ping_seconds=ping_seconds)
