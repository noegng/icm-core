"""Opt-in loopback playground. No browser-supplied paths, commands or private mode."""

import json
import secrets
import sqlite3
import tempfile
import threading
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .app import Session, SetupError
from .cli import EXAMPLE

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}
MAX_BODY = 64 * 1024
MAX_QUERY = 4_000
MAX_BUDGET = 1_000_000


class Server(ThreadingHTTPServer):
    # Finish any active routing before the temporary index is removed.
    daemon_threads = False

    def __init__(self, session, port, example):
        self.session = session
        self.lock = threading.Lock()
        self.info = {
            "example": example,
            "library": session.library.name,
            "budget": min(MAX_BUDGET, session.profile.budget),
            "max_query": MAX_QUERY,
            "max_budget": MAX_BUDGET,
        }
        # For a real library the only entry point is the link printed in the
        # terminal. The fragment never appears in an HTTP path or referrer.
        self.key = "" if example else secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.host = "127.0.0.1" if self.server_port == 80 else f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"
        self.url = self.origin + "/" + ("#" + self.key if self.key else "")


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        # Do not keep an access log or echo user input to the terminal.
        pass

    def reply(self, status, data=b"", mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.host]:
            return self.reply(403)
        if self.path not in ASSETS:
            return self.reply(404)
        name, mime = ASSETS[self.path]
        self.reply(200, (WEB / name).read_bytes(), mime)

    def do_POST(self):
        if (self.headers.get_all("Host") != [self.server.host]
                or self.headers.get_all("Origin") != [self.server.origin]
                or not secrets.compare_digest(self.headers.get("X-ICM-Session", "").encode(), self.server.key.encode())):
            return self.reply(403)
        if self.path not in ("/api/info", "/api/route"):
            return self.reply(404)
        if self.headers.get_content_type() != "application/json":
            return self.reply(415)
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1:
            return self.reply(400)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= MAX_BODY:
                return self.reply(413)
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path == "/api/info" and data == {}:
                return self.reply(200, json.dumps(self.server.info).encode())
            if self.path != "/api/route" or not isinstance(data, dict) or data.keys() != {"query", "budget"}:
                return self.reply(400)
            query, budget = data["query"], data["budget"]
            if (not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY or "\0" in query
                    or type(budget) is not int or not 1 <= budget <= MAX_BUDGET):
                return self.reply(400)
            query.encode("utf-8")  # JSON also accepts unpaired surrogate escapes.
        except (ValueError, RecursionError):
            return self.reply(400)
        try:
            with self.server.lock:
                result = self.server.session.route(query, budget, explain=True, include_sources=True)
        except (OSError, sqlite3.Error, ValueError, TypeError):
            # A changed profile or unavailable index must not expose old rules or local paths.
            return self.reply(503)
        self.reply(200, json.dumps(result).encode())


@contextmanager
def local_server(library=None, port=0):
    if not 0 <= port <= 65535:
        raise SetupError("Choose a port between 0 and 65535.")
    with tempfile.TemporaryDirectory(prefix="icm-ui-") as state:
        session = Session(library or EXAMPLE, state, "lexical")
        if session.profile.fallback["kind"] != "none":
            raise SetupError("The playground requires a library without a fallback. Use 'route' for this library.")
        with Server(session, port, library is None) as server:
            yield server


def run(library, port, no_open, out):
    with local_server(library, port) as server:
        print(f"ICM Core   {server.url}\nPress Ctrl+C to stop.", file=out, flush=True)
        if not no_open:
            # A text browser may block until it exits. Keep serving in the meantime.
            threading.Thread(target=webbrowser.open, args=(server.url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
