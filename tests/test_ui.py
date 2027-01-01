"""The local playground exercises the real router, without changing a library."""

import json
import os
import sys
import threading
import unittest
from contextlib import contextmanager
from html.parser import HTMLParser
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import EXAMPLE, LibraryCase
from icm_core import cli, ui
from icm_core.app import Session, SetupError

QUESTION = "How should I implement pagination?"


@contextmanager
def running(library=None):
    with ui.local_server(library) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def request(server, path, body=None, **headers):
    host, port = server.server_address
    conn = HTTPConnection(host, port, timeout=5)
    try:
        method = "GET" if body is None else "POST"
        if body is not None:
            headers.setdefault("Origin", f"http://{host}:{port}")
            headers.setdefault("Content-Type", "application/json")
            headers.setdefault("X-ICM-Session", server.url.partition("#")[2])
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def route(server, query, budget=2000):
    status, _, data = request(server, "/api/route", {"query": query, "budget": budget})
    if status != 200:
        raise AssertionError((status, data))
    return json.loads(data)


def snapshot(folder):
    return {p: p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


class Playground(LibraryCase):
    index = False

    def test_controls_cannot_be_shadowed_by_svg_ids(self):
        ids = []

        class Elements(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if "id" in dict(attrs):
                    ids.append(dict(attrs)["id"])

        Elements().feed((ui.WEB / "index.html").read_text(encoding="utf-8"))
        self.assertIn("reset", ids)
        self.assertCountEqual(ids, set(ids))

    def test_example_does_not_use_local_settings(self):
        before = snapshot(EXAMPLE)
        os.environ.update(ICM_LIBRARY=str(self.tmp / "missing"), ICM_BACKEND="e5",
                          ICM_STATE=str(self.tmp / "other"))
        config = self.home / ".config/icm-core/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("invalid!", encoding="utf-8")
        with running() as server:
            state = server.session.state
            self.assertEqual(server.server_address[0], "127.0.0.1")
            self.assertEqual(server.url, f"http://127.0.0.1:{server.server_port}/")
            self.assertTrue(json.loads(request(server, "/api/info", {})[2])["example"])
            result = route(server, QUESTION)
            self.assertIn("next_cursor", result["contexte"])
            self.assertEqual(result["backend"], "lexical")
        self.assertFalse((self.tmp / "other").exists())
        self.assertFalse(state.exists())
        self.assertEqual(before, snapshot(EXAMPLE))

    def test_exact_context_and_sources_even_with_a_tight_budget(self):
        reference = Session(self.lib, self.tmp / "reference", "lexical")
        with running() as server:
            for query, budget in [(QUESTION, 2000), ("Write the changelog then deploy to production", 2000),
                                  ("What is the capital of France?", 2000), ("/help", 2000),
                                  ("Deploy to production", 120), (QUESTION, 1)]:
                with self.subTest(query=query, budget=budget):
                    result = route(server, query, budget)
                    sources = result.pop("sources", [])
                    self.assertEqual(result, reference.route(query, budget, explain=True))
                    self.assertLessEqual(result["tokens"], budget)
                    if result["selection"]:
                        self.assertEqual("\n\n".join(s["text"] for s in sources), result["contexte"])
                    else:
                        self.assertEqual(sources, [])
            self.assertEqual([s["id"] for s in route(server, QUESTION)["sources"]],
                             ["CONTEXT.md", "development/CONTEXT.md", "development/api.md#1"])
            self.assertTrue(route(server, QUESTION, 1)["hors_budget"])

    def test_custom_library_is_explicit_private_and_read_only(self):
        article = self.lib / "development/api.md"
        expected = snapshot(self.lib)
        with running(self.lib) as server:
            self.assertTrue(server.url.partition("#")[2])
            self.assertEqual(request(server, "/api/info", {}, **{"X-ICM-Session": ""})[0], 403)
            info = json.loads(request(server, "/api/info", {})[2])
            self.assertFalse(info["example"])
            self.assertEqual(info["library"], self.lib.name)
            self.assertNotIn(str(self.tmp), json.dumps(info))
            self.assertIn("next_cursor", route(server, QUESTION)["contexte"])
            self.assertNotIn("personal/", json.dumps(route(server, "What tone does Alex prefer?")))
            self.assertEqual(request(server, "/api/route",
                                     {"query": QUESTION, "budget": 99, "private": True})[0], 400)
            self.assertEqual(expected, snapshot(self.lib))
            extra = "### A heading in the body\n\n<script>no()</script>"
            expected[article] += extra.encode()
            article.write_bytes(expected[article])
            sources = route(server, QUESTION)["sources"]
            self.assertIn(extra, sources[-1]["text"])
            self.assertEqual(len(sources), 3)
            self.assertEqual(expected, snapshot(self.lib))
            profile = self.lib / "icm.toml"
            expected[profile] = b'private = ["development/"]'
            profile.write_bytes(expected[profile])
            status, _, data = request(server, "/api/route", {"query": QUESTION, "budget": 2000})
            self.assertEqual(status, 503)
            self.assertNotIn(b"next_cursor", data)
            self.assertNotIn(str(self.tmp).encode(), data)
        self.assertEqual(expected, snapshot(self.lib))

    def test_only_bundled_assets_and_same_origin_json(self):
        with running() as server:
            for path, mime in [("/", "text/html"), ("/app.js", "text/javascript"),
                               ("/styles.css", "text/css"), ("/mark.svg", "image/svg+xml")]:
                status, headers, body = request(server, path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get_content_type(), mime)
                self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertTrue(body)
            for path in ("/api/info", "/api/route", "/../app.py", "/example_library/CONTEXT.md"):
                self.assertEqual(request(server, path)[0], 404)
            self.assertEqual(request(server, "/", Host="elsewhere.test")[0], 403)
            for origin in ("null", "https://example.org", "http://127.0.0.1:1", ""):
                status, headers, _ = request(server, "/api/info", {}, Origin=origin)
                self.assertEqual(status, 403)
                self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertEqual(request(server, "/api/info", {}, **{"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(request(server, "/api/route", b"x" * 70000)[0], 413)
            for body in (b"{", b"\xff", [], {}, {"query": " ", "budget": 1},
                         {"library": ".", "query": "x", "budget": 1}, {"query": "x" * 5000, "budget": 1},
                         {"query": "\ud800", "budget": 1}, {"query": True, "budget": 1},
                         *({"query": "x", "budget": n} for n in (False, 1.5, 0, -2, "3", 1000001))):
                self.assertEqual(request(server, "/api/route", body)[0], 400)

    def test_cli_and_fallback_safety(self):
        with patch("webbrowser.open") as browser, patch.object(ui.Server, "serve_forever"):
            output = StringIO()
            self.assertEqual(cli.main(["ui", "--no-open", "--port", "0"], out=output), 0)
            self.assertIn("http://127.0.0.1:", output.getvalue())
            browser.assert_not_called()
        opened = threading.Event()
        with patch("webbrowser.open", side_effect=lambda url: opened.set()) as browser, \
                patch.object(ui.Server, "serve_forever", side_effect=lambda: self.assertTrue(opened.wait(5))):
            output = StringIO()
            self.assertEqual(cli.main(["ui"], out=output), 0)
            browser.assert_called_once_with(output.getvalue().split()[2])
        help_text = self.run_cli("ui", "--help").stdout
        self.assertIn("bundled example", help_text)
        self.assertNotIn("$ICM_LIBRARY", help_text)
        for option in (["--port", "-1"], ["--port", "65536"], ["--state", "my-index"], ["--backend", "e5"]):
            self.assertNotEqual(self.run_cli("ui", "--no-open", *option, check=False).returncode, 0)
        self.assertNotEqual(self.run_cli("--state", "my-index", "ui", "--no-open", check=False).returncode, 0)
        (self.lib / "icm.toml").write_text(
            '[fallback]\nkind = "command"\ncommand = ["external-program"]\n', encoding="utf-8")
        with self.assertRaisesRegex(SetupError, "fallback"), ui.local_server(self.lib):
            self.fail("An external command cannot be part of a local preview")


if __name__ == "__main__":
    unittest.main()
