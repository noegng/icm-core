import json
import unittest

from helpers import LibraryCase


class Doctor(LibraryCase):
    def doctor(self, *extra):
        proc = self.run_cli("--library", str(self.lib), "doctor", "--json", *extra, check=False)
        return proc.returncode, {(f["area"], f["state"]) for f in json.loads(proc.stdout)}, proc.stdout

    def test_healthy_setup(self):
        code, states, raw = self.doctor("--home", str(self.home))
        self.assertEqual(code, 0)
        self.assertIn(("index", "ok"), states)
        self.assertIn(("mcp", "ok"), states)
        self.assertIn(("clients", "info"), states)
        self.assertNotIn(str(self.home / ".claude"), raw)

    def test_detects_missing_and_stale_index(self):
        (self.lib / "writing" / "new.md").write_text("# New\n\ntext\n")
        code, states, _ = self.doctor()
        self.assertEqual(code, 0)
        self.assertIn(("index", "warning"), states)
        (self.lib / ".icm" / "index.sqlite").unlink()
        code, states, _ = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn(("index", "error"), states)

    def test_edited_root_of_a_library_without_cards_is_stale(self):
        root = self.tmp / "bare"
        self.run_cli("init", str(root))
        for card in root.rglob("*.md"):
            if card.name not in ("CONTEXT.md", "INDEX.md"):
                card.unlink()
        self.run_cli("--library", str(root), "index")
        fresh = self.run_cli("--library", str(root), "doctor", "--json", check=False)
        self.assertIn(("index", "ok"), {(f["area"], f["state"]) for f in json.loads(fresh.stdout)})
        context = root / "CONTEXT.md"
        context.write_text(context.read_text() + "\nA new root rule.\n")
        stale = self.run_cli("--library", str(root), "doctor", "--json", check=False)
        self.assertIn(("index", "warning"), {(f["area"], f["state"]) for f in json.loads(stale.stdout)})

    def test_reports_client_entries_without_content(self):
        self.run_cli("--library", str(self.lib), "integrate", "claude-code", "--home", str(self.home), "--write")
        code, states, raw = self.doctor("--home", str(self.home))
        self.assertIn(("clients", "ok"), states)
        self.assertNotIn('"command"', raw)

    def test_reports_hermes_mcp_server_without_content(self):
        cfg = self.home / ".hermes" / "config.yaml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("# icm-core mention only\nmodel: demo\n", encoding="utf-8")
        code, states, raw = self.doctor("--home", str(self.home))
        self.assertEqual(code, 0)
        findings = json.loads(raw)
        hermes = next(f for f in findings if f["area"] == "clients" and f["text"].startswith("hermes:"))
        self.assertEqual(hermes["state"], "info")
        self.assertEqual(hermes["fix"], "icm-core integrate hermes")
        self.assertIn("limited YAML subset", raw)

        cfg.write_text(
            "mcp_servers:\n"
            "  other:\n"
            "    env:\n"
            "      NOTE: sentinel-do-not-print\n"
            "  icm-core:\n"
            "    command: \"/path/python3\"\n"
            "    args: [\"-I\"]\n",
            encoding="utf-8",
        )
        code, states, raw = self.doctor("--home", str(self.home))
        self.assertEqual(code, 0)
        findings = json.loads(raw)
        hermes = next(f for f in findings if f["area"] == "clients" and f["text"].startswith("hermes:"))
        self.assertEqual(hermes["state"], "ok")
        self.assertNotIn("sentinel-do-not-print", raw)
        self.assertNotIn("/path/python3", raw)

    def test_no_library(self):
        proc = self.run_cli("--library", str(self.tmp / "none"), "doctor", check=False)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("error", proc.stdout)


if __name__ == "__main__":
    unittest.main()
