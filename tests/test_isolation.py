"""State must belong to this library and the current private prefix policy."""

import json
import sqlite3
import unittest
from contextlib import closing

from helpers import LibraryCase
from icm_core import hooks
from icm_core.app import Session
from icm_core.mcp_server import Server
from icm_core.profile import Profile, ProfileError

QUESTION = "What tone does Alex prefer in answers?"


class StateIsolation(LibraryCase):
    def setUp(self):
        super().setUp()
        self.state = self.lib / ".icm"
        self.other = self.tmp / "Other space #1 % café"
        self.other.mkdir()
        (self.other / "CONTEXT.md").write_text("# A separate public library\n", encoding="utf-8")
        (self.other / "welcome.md").write_text("# Greetings\n\nSay hello.\n", encoding="utf-8")

    def test_different_library_cannot_read_or_reassign_index(self):
        other = Session(self.other, state=self.state, backend="lexical")
        with self.assertRaisesRegex(ValueError, "different library"):
            other.route(QUESTION)
        with self.assertRaisesRegex(ValueError, "different library"):
            other.index()
        self.assertIn("Alex", self.session().route(QUESTION, include_private=True)["contexte"])
        self.assertFalse((self.other / "INDEX.md").exists())

    def test_mcp_hook_cli_and_doctor_reject_shared_state(self):
        other = Session(self.other, state=self.state)
        server = Server(other)
        calls = [("icm_route", {"query": QUESTION}), ("icm_search", {"query": QUESTION}),
                 ("icm_read_section", {"id": "personal/preferences.md#0", "include_private": True})]
        for name, args in calls:
            with self.subTest(tool=name):
                reply = server.handle({"jsonrpc": "2.0", "method": "tools/call", "id": 1,
                                       "params": {"name": name, "arguments": args}})
                self.assertTrue(reply["result"]["isError"])
                self.assertNotIn("Alex", json.dumps(reply))
        event = {"hook_event_name": "UserPromptSubmit", "prompt": QUESTION}
        self.assertEqual(self.run_cli("--library", str(self.other), "--state", str(self.state),
                                      "hook", "codex", stdin=json.dumps(event)).stdout, "")
        for cmd in (["route", QUESTION], ["search", QUESTION], ["doctor", "--json"]):
            result = self.run_cli("--library", str(self.other), "--state", str(self.state), *cmd, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Alex", result.stdout + result.stderr)
            self.assertIn("different library", result.stdout + result.stderr)

    def test_removed_policy_cannot_reveal_indexed_private_cards(self):
        (self.lib / "icm.toml").unlink()
        with self.assertRaisesRegex(ValueError, "private"):
            self.session().route(QUESTION)
        with self.assertRaisesRegex(ValueError, "private"):
            self.session().route("/help")

    def test_running_session_requires_restart_when_policy_changes(self):
        old = self.session()
        target = self.lib / "icm.toml"
        target.write_text(target.read_text(encoding="utf-8").replace('"personal/"', '"personal/", "writing/"'),
                          encoding="utf-8")
        query = "Write a changelog"
        with self.assertRaisesRegex(ValueError, "private"):
            old.route(query)
        Session(self.lib, backend="lexical").index()
        with self.assertRaisesRegex(ValueError, "private"):
            old.route(query)
        self.assertNotIn("writing/", self.session().route(query)["contexte"])

    def test_unbound_state_needs_explicit_reindex(self):
        session = self.session()
        with closing(sqlite3.connect(session.index_path)) as db, db:
            db.execute("DELETE FROM meta WHERE key NOT IN ('schema', 'backend')")
        with self.assertRaisesRegex(ValueError, "index"):
            session.route(QUESTION)
        Session(self.lib, backend="lexical").index()
        self.assertIn("Alex", self.session().route(QUESTION, include_private=True)["contexte"])

    def test_unicode_and_reserved_uri_characters_roundtrip(self):
        session = Session(self.other, state=self.tmp / "données #a?b %", backend="lexical")
        session.index()
        self.assertIn("Say hello.", session.route("Greetings")["contexte"])
        self.assertNotIn(str(self.other).encode(), session.index_path.read_bytes())

    def test_private_paths_are_portable(self):
        for prefix in ("", "///", "./personal/", "personal//", "../personal/", "personal\\", "/personal/"):
            with self.subTest(prefix=prefix), self.assertRaises(ProfileError):
                Profile({"private": [prefix]})

    def test_linked_index_refused_before_read_or_write(self):
        session = self.session()
        target = self.tmp / "stored.sqlite"
        session.index_path.rename(target)
        session.index_path.symlink_to(target)
        for action in (session.index, lambda: hooks.prepare(QUESTION, session)):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "symlink"):
                action()


if __name__ == "__main__":
    unittest.main()
