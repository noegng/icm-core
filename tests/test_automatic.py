"""Freshness and access are properties of a request, including in a long-lived client."""

import concurrent.futures
import json
import os
import sqlite3
from contextlib import closing
from unittest.mock import patch

from helpers import LibraryCase
from icm_core import hooks, store
from icm_core.app import Session
from icm_core.engine import Router
from icm_core.mcp_server import Server


class AutomaticIndex(LibraryCase):
    index = False

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "plain"
        self.root.mkdir()
        self.parent = self.root / "CONTEXT.md"
        self.parent.write_text("PARENT_A", encoding="utf-8")
        self.card = self.root / "river.md"
        self.card.write_text("# River\n## Ferry\nRULE_A", encoding="utf-8")
        self.other = self.root / "station.md"
        self.other.write_text("# Station\n## Trains\nOTHER", encoding="utf-8")
        self.s = Session(self.root, backend="lexical")
        self.index_file = self.s.index_path

    def ask(self, query="Ferry"):
        return self.s.route(query)["contexte"]

    def test_cli_first_read_and_incremental_refresh_leave_sources_alone(self):
        args = ["--library", str(self.root), "route", "Ferry"]
        self.assertIn("RULE_A", self.run_cli(*args).stdout)
        self.assertFalse((self.root / "INDEX.md").exists())
        self.assertTrue(self.index_file.is_file())
        before = self.index_file.read_bytes()
        self.assertIn("RULE_A", self.ask())
        self.assertEqual(self.index_file.read_bytes(), before)
        stat = self.card.stat()
        self.card.write_text("# River\n## Ferry\nRULE_B", encoding="utf-8")
        os.utime(self.card, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with patch.object(store, "refresh", wraps=store.refresh) as refresh:
            self.assertIn("RULE_B", self.ask())
            self.assertEqual(refresh.call_count, 1)
        with closing(sqlite3.connect(self.index_file)) as db:
            self.assertIn("RULE_B", db.execute("SELECT data FROM docs WHERE id='river.md#0'").fetchone()[0])
            self.assertEqual(2, db.execute("SELECT rowid FROM docs WHERE id='station.md#0'").fetchone()[0])
        self.assertEqual(self.card.stat().st_mtime_ns, stat.st_mtime_ns)
        self.assertFalse((self.root / "INDEX.md").exists())

    def test_add_rename_delete_parent_and_existing_catalogue(self):
        self.s.index()
        catalog = self.root / "INDEX.md"
        before = catalog.read_bytes()
        new = self.root / "dock.md"
        new.write_text("# Pier\n## Sailing\nBOAT", encoding="utf-8")
        self.assertIn("BOAT", self.ask("Sailing"))
        renamed = new.rename(self.root / "jetty.md")
        self.assertIn("jetty.md", self.ask("Sailing"))
        self.parent.write_text("PARENT_B", encoding="utf-8")
        self.assertIn("PARENT_B", self.ask())
        renamed.unlink()
        self.assertEqual(self.ask("Sailing"), "")
        self.assertEqual(catalog.read_bytes(), before)

    def test_mcp_hook_and_diagnostics_do_not_write(self):
        self.s.index()
        original = self.index_file.read_bytes()
        server = Server(self.s)
        self.assertIn("RULE_A", server.call("icm_route", {"query": "Ferry"})["contexte"])
        self.card.write_text("# River\n## Locks\nRULE_B", encoding="utf-8")
        self.assertIn("RULE_B", server.call("icm_read_section", {"id": "river.md#0"})["body"])
        self.assertEqual(server.call("icm_search", {"query": "Locks"})["results"][0]["heading"], "Locks")
        self.assertIn("RULE_B", str(hooks.prepare("Locks", self.s)))
        self.run_cli("--library", str(self.root), "doctor", "--routing")
        self.assertEqual(self.index_file.read_bytes(), original)

    def test_move_into_private_folder_across_all_reads(self):
        vault = self.root / "vault"
        vault.mkdir()
        (vault / "CONTEXT.md").write_text("SEALED", encoding="utf-8")
        (self.root / "icm.toml").write_text('private = ["vault/"]', encoding="utf-8")
        s = Session(self.root, backend="lexical")
        s.index()
        server = Server(s)
        new = self.card.rename(vault / "river.md")
        new.write_text("# River\n## Ferry\nHIDDEN", encoding="utf-8")
        for tool, args in (("icm_route", {"query": "Ferry", "explain": True}),
                           ("icm_search", {"query": "Ferry"}), ("icm_read_section", {"id": "river.md#0"})):
            r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": tool, "arguments": args}})["result"]
            self.assertEqual(bool(r.get("isError")), tool == "icm_read_section")
            for marker in ("vault/", "RULE_A", "HIDDEN", "SEALED"):
                self.assertNotIn(marker, str(r))
        self.assertIsNone(hooks.prepare("Ferry", s))
        self.assertIn("HIDDEN", s.route("Ferry", include_private=True)["contexte"])
        self.assertFalse(s.route("Ferry")["contexte"])

    def test_new_private_obligation_blocks_before_budget(self):
        vault = self.root / "vault"
        vault.mkdir()
        parent = vault / "CONTEXT.md"
        parent.write_text("SEALED", encoding="utf-8")
        (vault / "x.md").write_text("# Hidden\nSecret", encoding="utf-8")
        (self.root / "icm.toml").write_text('private = ["vault/"]', encoding="utf-8")
        s = Session(self.root, backend="lexical")
        s.index()
        server = Server(s)
        parent.write_text("---\nrequired_for: [ferry]\n---\nSEALED", encoding="utf-8")
        for budget in (1, 2000):
            z = server.call("icm_route", {"query": "Ferry", "budget": budget, "explain": True})
            self.assertTrue(z.get("blocked"))
            self.assertNotIn("SEALED", str(z))
            self.assertFalse(z["contexte"] or z["selection"] or z["hors_budget"])

    def test_invalid_source_never_falls_back_to_cached_text(self):
        self.s.index()
        self.card.rename(self.root / "DO_NOT_PRINT.md").write_text("---\ntags: 5\n---\n# Ferry", encoding="utf-8")
        proc = self.run_cli("--library", str(self.root), "route", "Ferry", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("icm-core", proc.stderr)
        self.assertNotIn("DO_NOT_PRINT", proc.stderr)
        self.assertFalse(proc.stdout)

    def test_refuse_drift_during_routing(self):
        self.s.index()
        route = Router.route

        def change(router, *args, **kw):
            result = route(router, *args, **kw)
            self.card.unlink()
            return result

        with patch.object(Router, "route", change), self.assertRaises(ValueError):
            self.ask()

    def test_read_only_storage_uses_memory(self):
        self.s.index()
        original = self.index_file.read_bytes()
        self.card.write_text("# Ferry\nREVISED", encoding="utf-8")
        self.index_file.chmod(0o400)
        try:
            self.assertIn("REVISED", self.ask())
            self.assertEqual(original, self.index_file.read_bytes())
        finally:
            self.index_file.chmod(0o600)

    def test_simultaneous_first_use_and_update(self):
        def read(_):
            return Session(self.root, backend="lexical").route("Ferry")["contexte"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for marker in ("ONE", "TWO"):
                self.card.write_text("# Ferry\n" + marker, encoding="utf-8")
                results = list(pool.map(read, range(8)))
                self.assertTrue(all(marker in text for text in results))

    def test_cache_payload_and_profile_are_checked(self):
        self.s.index()
        with closing(sqlite3.connect(self.index_file)) as db, db:
            db.execute("UPDATE docs SET data=replace(data, 'RULE_A', 'FORGED')")
        with self.assertRaises(ValueError):
            self.ask()
        (self.root / "icm.toml").write_text("budget = 1", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.ask()

    def test_handwritten_catalog_is_not_an_index_input(self):
        catalog = self.root / "INDEX.md"
        catalog.write_text("# Handwritten", encoding="utf-8")
        self.assertIn("RULE_A", self.ask())
        self.assertEqual(catalog.read_text(encoding="utf-8"), "# Handwritten")
        with self.assertRaisesRegex(ValueError, "protected"):
            self.s.index()

    def test_profile_change_is_checked_even_if_cache_is_current(self):
        self.s.index()
        server = Server(self.s)
        config = self.root / "icm.toml"
        config.write_text('private = ["river.md"]', encoding="utf-8")
        for tool, args in (("icm_route", {"query": "Ferry"}), ("icm_search", {"query": "Ferry"}),
                           ("icm_read_section", {"id": "river.md#0"})):
            r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": tool, "arguments": args}})["result"]
            self.assertTrue(r["isError"])
            for fragment in ("RULE_A", "river.md", str(self.root)):
                self.assertNotIn(fragment, str(r))
        config.write_text("budget = 1", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "restart"):
            self.ask()

    def test_invalid_profile_diagnostic_does_not_repeat_input(self):
        (self.root / "icm.toml").write_text("PRIVATE_CANARY = 5", encoding="utf-8")
        proc = self.run_cli("--library", str(self.root), "route", "Ferry", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("icm.toml", proc.stderr)
        self.assertNotIn("PRIVATE_CANARY", proc.stderr)
        self.assertNotIn(str(self.root), proc.stderr)

    def test_first_read_without_write_access_uses_memory(self):
        with patch("icm_core.maintenance.os.link", side_effect=PermissionError(13, "denied")):
            self.assertIn("RULE_A", self.ask())
        self.assertFalse(self.index_file.exists())

    def test_failed_refresh_leaves_previous_transaction_intact_and_retries(self):
        self.s.index()
        self.card.write_text("# Ferry\nREVISED", encoding="utf-8")
        with patch.object(store, "label_df", side_effect=sqlite3.OperationalError("CANARY")):
            with self.assertRaises(ValueError) as caught:
                self.ask()
            self.assertNotIn("CANARY", str(caught.exception))
        with closing(sqlite3.connect(self.index_file)) as db:
            self.assertIn("RULE_A", db.execute("SELECT data FROM docs WHERE id='river.md#0'").fetchone()[0])
        self.assertIn("REVISED", self.ask())

    def test_empty_folder_explains_how_to_start(self):
        missing = self.run_cli("route", "Ferry", check=False)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("icm-core init", missing.stderr)
        explicit = self.run_cli("--library", str(self.tmp), "route", "Ferry", check=False)
        self.assertIn("CONTEXT.md", explicit.stderr)
        self.assertNotIn(str(self.tmp), explicit.stderr)

    def test_damaged_derived_index_never_gives_a_silent_hook_miss(self):
        self.s.index()
        with closing(sqlite3.connect(self.index_file)) as db, db:
            db.execute("DROP TABLE terms")
        event = {"hook_event_name": "UserPromptSubmit", "prompt": "Ferry"}
        result = self.run_cli("--library", str(self.root), "hook", "codex", stdin=json.dumps(event))
        self.assertIn("unavailable", result.stdout)
        self.assertNotIn("RULE_A", result.stdout)
        self.assertNotIn(str(self.root), result.stdout)

    def test_stale_derived_rows_are_not_authoritative(self):
        self.s.index()
        with closing(sqlite3.connect(self.index_file)) as db, db:
            db.execute("INSERT INTO intents VALUES('river.md#0',0,'BAD_HINT',NULL)")
        with self.assertRaises(ValueError) as caught:
            self.ask()
        self.assertNotIn("BAD_HINT", str(caught.exception))

    def test_first_use_without_hard_links(self):
        import errno

        with patch("icm_core.maintenance.os.link", side_effect=OSError(errno.ENOTSUP, "not supported")):
            self.assertIn("RULE_A", self.ask())
        self.assertFalse(self.index_file.exists())

    def test_bad_frequencies_are_rejected_and_doctor_offers_a_new_state(self):
        from icm_core import doctor

        self.s.index()
        with closing(sqlite3.connect(self.index_file)) as db, db:
            db.execute("UPDATE meta SET value=? WHERE key='label_df'",
                       (json.dumps({"cards": 1, "folders": 99, "words": {"CANARY": [1, 50]}}),))
        with self.subTest("routing"), self.assertRaisesRegex(ValueError, "fresh --state"):
            self.ask()
        findings = doctor.run(self.root)
        self.assertNotIn("CANARY", str(findings))
        self.assertTrue(any(f["area"] == "index" and f["state"] == "error" and "fresh --state" in f["fix"]
                            for f in findings))
