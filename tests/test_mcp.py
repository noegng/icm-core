import json
import subprocess
import sys
import unittest

from helpers import LAUNCHER, LibraryCase, clean_env


class Mcp(LibraryCase):
    def session_io(self, messages):
        lines = "".join((m if isinstance(m, str) else json.dumps(m)) + "\n" for m in messages)
        proc = subprocess.run([sys.executable, "-I", str(LAUNCHER), "mcp", "--library", str(self.lib)],
                              input=lines, capture_output=True, text=True, env=clean_env(self.home), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def call(self, i, name, args):
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}

    def test_handshake_and_tools(self):
        replies = self.session_io([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            self.call(3, "icm_route", {"query": "Deploy to production tonight"}),
            self.call(4, "icm_search", {"query": "pagination cursor", "limit": 2}),
            self.call(5, "icm_read_section", {"id": "development/api.md#1"}),
            {"jsonrpc": "2.0", "id": 6, "method": "ping"},
        ])
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, 5, 6])
        init = replies[0]["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertEqual(init["serverInfo"]["name"], "icm-core")
        tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
        self.assertEqual(set(tools), {"icm_route", "icm_search", "icm_read_section"})
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools.values()))
        route = replies[2]["result"]["structuredContent"]
        self.assertEqual(route["selection"][0]["id"].split("#")[0], "operations/deploy.md")
        self.assertEqual(json.loads(replies[2]["result"]["content"][0]["text"]), route)
        self.assertEqual(len(replies[3]["result"]["structuredContent"]["results"]), 2)
        section = replies[4]["result"]["structuredContent"]
        self.assertIn("next_cursor", section["body"])
        self.assertEqual(section["parents"][0]["path"], "CONTEXT.md")

    def test_private_needs_explicit_flag(self):
        q = "What tone does Alex prefer in answers?"
        hidden, shown = self.session_io([
            self.call(1, "icm_route", {"query": q}),
            self.call(2, "icm_route", {"query": q, "include_private": True}),
        ])
        self.assertEqual(hidden["result"]["structuredContent"]["selection"], [])
        self.assertIn("personal/preferences.md", shown["result"]["content"][0]["text"])

    def test_errors_never_crash_the_transport(self):
        replies = self.session_io([
            "{not json",
            self.call(1, "icm_route", {"query": ""}),
            self.call(2, "icm_route", {"query": "x", "budget": 0}),
            self.call(3, "icm_read_section", {"id": "../../etc/passwd"}),
            self.call(4, "nope", {}),
            {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 6, "method": "ping"},
        ])
        self.assertEqual(replies[0]["error"]["code"], -32700)
        for reply in replies[1:5]:
            self.assertTrue(reply["result"]["isError"], reply)
        self.assertEqual(replies[5]["error"]["code"], -32601)
        self.assertEqual(replies[6]["result"], {})

    def test_oversized_message_is_refused_and_the_next_one_served(self):
        import io
        from icm_core import mcp_server
        big = json.dumps(self.call(1, "icm_route", {"query": "x" * (mcp_server.MAX_LINE + 10)}))
        out = io.StringIO()
        mcp_server.serve(self.session(), stdin=io.StringIO(big + "\n" + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}) + "\n"),
                         stdout=out)
        first, second = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(first["error"]["code"], -32700)
        self.assertEqual(second, {"jsonrpc": "2.0", "id": 2, "result": {}})

    def test_missing_index_is_reported(self):
        (self.lib / ".icm" / "index.sqlite").unlink()
        (reply,) = self.session_io([self.call(1, "icm_search", {"query": "deploy"})])
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("icm-core index", reply["result"]["content"][0]["text"])

    def test_non_object_params_are_invalid(self):
        replies = self.session_io([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": "icm_route"},
        ])
        self.assertEqual([r["error"]["code"] for r in replies], [-32602, -32602])


if __name__ == "__main__":
    unittest.main()
