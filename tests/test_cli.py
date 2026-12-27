import io
import sqlite3
import json
import unittest

from helpers import LibraryCase


class Cli(LibraryCase):
    index = False

    def test_first_run_from_a_blank_folder(self):
        target = self.tmp / "fresh"
        out = self.run_cli("init", str(target), "--example").stdout
        self.assertIn("Library created", out)
        stats = json.loads(self.run_cli("--library", str(target), "index").stdout)
        self.assertEqual((stats["sections"], stats["backend"]), (14, "lexical"))
        self.assertTrue((target / "INDEX.md").is_file())
        self.assertEqual(self.run_cli("--library", str(target), "check").stdout.split()[0], "14")
        route = json.loads(self.run_cli("--library", str(target), "route", "--json",
                                        "How should I paginate this list endpoint?").stdout)
        self.assertEqual(route["selection"][0]["id"], "development/api.md#1")
        self.assertEqual(route["token_counter"], "estimate")

    def test_skeleton_library_and_refusals(self):
        target = self.tmp / "mine"
        self.run_cli("init", str(target))
        self.run_cli("--library", str(target), "index")
        out = self.run_cli("--library", str(target), "route", "review this pull request").stdout
        self.assertIn("Read the linked issue first", out)
        again = self.run_cli("init", str(target), check=False)
        self.assertEqual(again.returncode, 2)
        self.assertIn("not empty", again.stderr)
        bad_limit = self.run_cli("--library", str(target), "search", "review", "--limit", "-1", check=False)
        self.assertEqual(bad_limit.returncode, 2)
        (target / "INDEX.md").unlink()
        (target / "INDEX.md").mkdir()
        odd = self.run_cli("--library", str(target), "index", check=False)
        self.assertEqual(odd.returncode, 2)
        self.assertNotIn("Traceback", odd.stderr)
        missing = self.run_cli("--library", str(self.tmp / "nowhere"), "route", "x", check=False)
        self.assertEqual(missing.returncode, 2)

    def test_slash_shortcut(self):
        self.run_cli("--library", str(self.lib), "index")
        out = self.run_cli("--library", str(self.lib), "/help").stdout
        self.assertIn("/security-review", out)

    def test_eval_and_check_staleness(self):
        self.run_cli("--library", str(self.lib), "index")
        cases = self.tmp / "cases.json"
        cases.write_text(json.dumps({"Deploy to production tonight": ["operations/deploy.md"]}))
        report = json.loads(self.run_cli("--library", str(self.lib), "eval", str(cases), "--json").stdout)
        self.assertEqual(report["summary"]["exact"], 1)
        (self.lib / "writing" / "new.md").write_text("# New card\n\nSome text.\n")
        stale = self.run_cli("--library", str(self.lib), "check", check=False)
        self.assertEqual(stale.returncode, 1)
        self.assertIn("writing/INDEX.md", stale.stdout)

    def test_integrate_write_needs_explicit_home(self):
        out = self.run_cli("--library", str(self.lib), "integrate", "codex").stdout
        self.assertIn("mcp_servers.icm-core", out)
        refused = self.run_cli("--library", str(self.lib), "integrate", "codex", "--write", check=False)
        self.assertEqual(refused.returncode, 2)
        self.assertFalse((self.home / ".codex").exists())

    def test_damaged_index_and_missing_fts5_give_a_clear_message(self):
        target = self.tmp / "lib2"
        self.run_cli("init", str(target), "--example")
        self.run_cli("--library", str(target), "index")
        (target / ".icm" / "index.sqlite").write_text("not a database")
        proc = self.run_cli("--library", str(target), "route", "pagination", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("icm-core index", proc.stderr)
        from icm_core.cli import sqlite_message
        hint = sqlite_message(sqlite3.OperationalError("no such module: fts5"))
        self.assertIn("FTS5", hint)
        self.assertIn("Python 3.11+", hint)

    def test_pipes_are_switched_to_utf8(self):
        from icm_core.cli import utf8_pipes
        stdin = io.TextIOWrapper(io.BytesIO("élan · ok\n".encode()), encoding="cp1252")
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        utf8_pipes((stdin, stdout))
        self.assertEqual(stdin.readline(), "élan · ok\n")
        stdout.write("·")
        stdout.flush()
        self.assertEqual(stdout.buffer.getvalue(), "·".encode())


if __name__ == "__main__":
    unittest.main()
