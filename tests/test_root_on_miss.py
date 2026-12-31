"""Verify the shipped opt-in against every recorded R and default context."""

import json
import sys
import unittest

from helpers import CORE, LibraryCase
from icm_core import hooks
from icm_core.app import Session
from icm_core.engine import Router
from icm_core.mcp_server import Server
from icm_core.profile import Profile, ProfileError

STUDY = CORE / "benchmark" / "followup"
sys.path.insert(0, str(STUDY))
from study import BUDGET, RAW, estimate, library, material, observe, read, without_time

UNKNOWN = "Which holidays are observed here?"


class Replay(unittest.TestCase):
    def test_native_arms_match_all_observations(self):
        observations = read(RAW)["results"]
        books, tasks = material("test")
        for name in sorted({t["book"] for t in tasks}):
            book = books[name]
            with library(book) as (db, config, root):
                for arm in ("0", "R"):
                    profile = Profile({**config, "root_on_miss": arm == "R"})
                    router = Router(db, profile=profile)
                    for t in tasks:
                        if t["book"] != name:
                            continue
                        with self.subTest(arm=arm, key=t["id"]):
                            result = router.route(t["query"], BUDGET, estimate, exclude=profile.private)
                            self.assertEqual(observe(result, book, root),
                                             without_time(observations[arm][t["id"]]))


class RootOnMiss(LibraryCase):
    def opt_in(self):
        profile = self.lib / "icm.toml"
        profile.write_text("root_on_miss = true\n" + profile.read_text(encoding="utf-8"), encoding="utf-8")
        return self.session()

    def test_explicit_and_unambiguous(self):
        self.assertFalse(self.session().route(UNKNOWN)["contexte"])
        for value in (1, "false", [], None):
            with self.subTest(value=value), self.assertRaises(ProfileError):
                Profile({"root_on_miss": value})
        session = self.opt_in()
        result = session.route(UNKNOWN)
        self.assertEqual(result["selection"], [])
        self.assertIn("### CONTEXT.md\n# Example library", result["contexte"])
        self.assertEqual(session.route(UNKNOWN, budget=result["tokens"])["contexte"], result["contexte"])
        small = session.route(UNKNOWN, budget=result["tokens"] - 1)
        self.assertEqual((small["contexte"], small["tokens"], small["hors_budget"]), ("", 0, ["CONTEXT.md"]))

    def test_existing_results_and_exclusions_unchanged(self):
        queries = ["", "ok", "/help", "/postmortem", "/unknown", "Not for an incident",
                   "What tone does Alex prefer in answers?", "How to paginate an API endpoint?"]
        before = self.session()
        expected = [before.route(q) for q in queries]
        session = self.opt_in()
        for query, want in zip(queries, expected):
            with self.subTest(query=query):
                self.assertEqual(session.route(query), want)
        result = session.route("How to paginate an API endpoint?", budget=50)
        self.assertTrue(result["hors_budget"])
        self.assertFalse(result["contexte"])

    def test_works_without_cards_and_refreshes_the_indexed_root(self):
        root = self.tmp / "empty"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Public\n\nGive sources.\n", encoding="utf-8")
        (root / "icm.toml").write_text("root_on_miss = true\n", encoding="utf-8")
        session = Session(root, backend="lexical")
        session.index()
        db, router, _ = session.open_router()
        try:
            (root / "CONTEXT.md").write_text("# Local draft\n\nUnfinished.\n", encoding="utf-8")
            # An open snapshot must not mix in new rules from disk.
            self.assertEqual(router.route(UNKNOWN, 2000, session.count)["contexte"],
                             "### CONTEXT.md\n# Public\n\nGive sources.")
        finally:
            db.close()
        self.assertEqual(session.route(UNKNOWN)["contexte"], "### CONTEXT.md\n# Local draft\n\nUnfinished.")

    def test_mcp_cli_and_hooks(self):
        session = self.opt_in()
        result = session.route(UNKNOWN)
        reply = Server(session).call("icm_route", {"query": UNKNOWN})
        self.assertEqual(reply, result)
        output = self.run_cli("--library", str(self.lib), "route", "--json", UNKNOWN)
        self.assertEqual(json.loads(output.stdout)["contexte"], result["contexte"])
        hook = hooks.prepare(UNKNOWN, session)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(result["contexte"], hook)
        self.assertIn(session.profile.hook["partial"], hook)
        self.assertIsNone(hooks.prepare("What tone does Alex prefer in answers?", session))


if __name__ == "__main__":
    unittest.main()
