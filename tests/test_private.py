"""Private prefixes never leave through any read path unless explicitly requested."""
import json
import subprocess
import sys
import unittest

from helpers import LAUNCHER, LibraryCase, clean_env

PRIVATE_ID = "personal/preferences.md#0"
QUERY = "What tone does Alex prefer in answers?"


class PrivatePrefixes(LibraryCase):
    def mcp(self, *calls):
        lines = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                    "params": {"name": name, "arguments": args}}) + "\n"
                        for i, (name, args) in enumerate(calls, 1))
        proc = subprocess.run([sys.executable, "-I", str(LAUNCHER), "mcp", "--library", str(self.lib)],
                              input=lines, capture_output=True, text=True, env=clean_env(self.home), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line)["result"] for line in proc.stdout.splitlines()]

    def test_mcp_search_and_read_section_hide_private_by_default(self):
        search, shown, read, read_shown = self.mcp(
            ("icm_search", {"query": QUERY}),
            ("icm_search", {"query": QUERY, "include_private": True}),
            ("icm_read_section", {"id": PRIVATE_ID}),
            ("icm_read_section", {"id": PRIVATE_ID, "include_private": True}),
        )
        self.assertNotIn("personal/", json.dumps(search["structuredContent"]))
        self.assertIn(PRIVATE_ID, [r["id"] for r in shown["structuredContent"]["results"]])
        self.assertTrue(read["isError"])
        self.assertEqual(read["content"][0]["text"], f"Unknown section: {PRIVATE_ID}")
        self.assertIn("Alex", read_shown["structuredContent"]["body"])

    def test_cli_search_hides_private_by_default(self):
        hidden = self.run_cli("--library", str(self.lib), "search", QUERY).stdout
        shown = self.run_cli("--library", str(self.lib), "search", QUERY, "--private").stdout
        self.assertNotIn("personal/", hidden)
        self.assertIn(PRIVATE_ID, shown)

    def test_help_does_not_list_private_commands(self):
        card = self.lib / "personal" / "preferences.md"
        card.write_text(card.read_text().replace('description: "Fictional writing preferences."',
                                                 'description: "Fictional writing preferences."\ncommand: /tone'))
        from icm_core.app import Session
        session = Session(self.lib, backend="lexical")
        session.index()
        hidden = session.route("/help")["contexte"]
        self.assertNotIn("/tone", hidden)
        self.assertNotIn("personal/", json.dumps(session.route("/help tone")))
        self.assertNotIn("Alex", json.dumps(session.route("/tone")))
        self.assertIn("/tone", session.route("/help", include_private=True)["contexte"])


if __name__ == "__main__":
    unittest.main()
