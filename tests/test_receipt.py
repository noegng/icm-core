"""Explanations and receipts: replayable, silent about the request and private cards, never automatic."""

import contextlib
import hashlib
import json
import sqlite3
import sys
import tracemalloc
import unittest
from unittest import mock

from helpers import LibraryCase
from icm_core import receipt
from icm_core.app import Session

ASK = "How should I paginate this list endpoint, this is not an incident"
PRIVATE = "What tone does Alex prefer in answers?"


class Receipts(LibraryCase):
    def setUp(self):
        super().setUp()
        self.file = self.tmp / "receipt.json"
        self.base = ("--library", str(self.lib))

    def make(self, *query, **kw):
        self.run_cli(*self.base, "route", "--receipt", str(self.file), *query, **kw)
        return json.loads(self.file.read_text(encoding="utf-8"))

    def replay(self, *args):
        proc = self.run_cli(*self.base, "replay", str(self.file), *args, check=False)
        return proc.returncode, json.loads(proc.stdout) if proc.stdout else proc.stderr

    def test_explain_gives_a_reason_per_candidate_and_changes_nothing(self):
        session = self.session()
        plain, told = session.route(ASK), session.route(ASK, explain=True)
        info = told.pop("explain")
        self.assertEqual(told, plain)
        self.assertEqual(info, session.route(ASK, explain=True)["explain"])
        verdicts = {c["id"]: c["verdict"] for c in info["clauses"][0]["candidates"]}
        self.assertEqual(verdicts["development/api.md#1"], "selected")
        self.assertEqual(verdicts["operations/incident.md#1"], "negated domain")
        self.assertEqual({k for k, v in verdicts.items() if v == "selected"}, {i["id"] for i in plain["selection"]})
        out = self.run_cli(*self.base, "route", "--explain", ASK).stdout
        self.assertIn("negated domain", out)

    def test_explain_never_names_a_private_card(self):
        for query in (PRIVATE, "tone of the release notes", "/tone"):
            text = json.dumps(self.session().route(query, explain=True))
            self.assertNotIn("personal/", text)

    def test_nothing_is_written_unless_asked(self):
        before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        self.run_cli(*self.base, "route", "--explain", "--json", ASK)
        self.run_cli(*self.base, "search", ASK)
        self.assertEqual({p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}, before)

    def test_receipt_leaves_the_request_out(self):
        data = self.make(ASK)
        text = self.file.read_text(encoding="utf-8").lower()
        for word in ("paginate", "incident", "list endpoint"):
            self.assertNotIn(word, text)
        self.assertEqual(data["decision"]["sections"], ["development/api.md#1", "development/api.md#0"])
        self.assertEqual(self.replay(ASK)[0], 0)
        code, error = self.replay()
        self.assertEqual(code, 2)
        self.assertIn("does not hold the request", error)
        self.assertEqual(self.replay("Deploy to production tonight")[0], 1)

    def test_receipt_is_deterministic_and_never_overwritten(self):
        first = self.make("--as-of", "2026-01-01", ASK)
        self.assertEqual(self.run_cli(*self.base, "route", "--receipt", str(self.file), ASK, check=False).returncode, 2)
        self.file.unlink()
        self.assertEqual(self.make("--as-of", "2026-01-01", ASK), first)

    def test_request_is_stored_on_demand_only(self):
        self.assertEqual(self.make("--with-request", ASK)["request"], ASK)
        self.assertEqual(self.replay()[0], 0)
        self.assertEqual(self.run_cli(*self.base, "route", "--with-request", ASK, check=False).returncode, 2)

    def test_replay_separates_changed_inputs_from_a_changed_decision(self):
        self.make(ASK)
        flaky, api = self.lib / "development/testing/flaky.md", self.lib / "development/api.md"
        flaky.write_text(flaky.read_text(encoding="utf-8") + "\nNew line.\n", encoding="utf-8")
        Session(self.lib).index()
        code, report = self.replay(ASK)
        self.assertEqual((code, report["changed_inputs"], report["changed_decision"]), (0, ["index"], []))
        api.write_text(api.read_text(encoding="utf-8").replace("---\n", "---\nstatus: archived\n", 1), encoding="utf-8")
        Session(self.lib).index()
        code, report = self.replay(ASK)
        self.assertEqual(code, 1)
        self.assertIn("sections", report["changed_decision"])
        self.assertEqual(report["after"]["withheld"][0]["reason"], "archived")

    def test_replay_uses_the_recorded_date(self):
        card = self.lib / "development/api.md"
        card.write_text(card.read_text(encoding="utf-8").replace("---\n", "---\nvalid_until: 2026-01-31\n", 1), encoding="utf-8")
        session = Session(self.lib)
        session.index()
        for day, found in (("2026-01-31", True), ("2026-02-01", False)):
            # What an ordinary route would have stored on that day.
            options = {**session.options(), "as_of": day}
            data = session.receipt(ASK, options)
            self.assertEqual(bool(data["decision"]["sections"]), found)
            self.assertTrue(receipt.compare(data, session.receipt(ASK, data["options"]))["same_decision"])

    def test_private_sections_are_counted_and_need_consent_to_replay(self):
        data = self.make("--private", PRIVATE)
        text = self.file.read_text(encoding="utf-8")
        self.assertNotIn("personal/", text)
        self.assertEqual((data["decision"]["private_sections"], data["decision"]["context_sha256"]), (1, None))
        code, error = self.replay(PRIVATE)
        self.assertEqual(code, 2)
        self.assertIn("--private", error)
        self.assertEqual(self.replay(PRIVATE, "--private")[0], 0)

    def test_one_routing_gives_both_the_answer_and_its_receipt(self):
        calls, script = self.tmp / "calls", self.tmp / "stage.py"
        # A second stage that never answers twice the same way.
        script.write_text("import json,os,sys\nd=json.load(sys.stdin)\nn=os.path.getsize(sys.argv[1]) if os.path.exists(sys.argv[1]) else 0\n"
                          "open(sys.argv[1],'a').write('x')\n"
                          "print(json.dumps({'choice': d['allowed'][n % len(d['allowed'])] if n % 2 == 0 else 'NONE'}))\n",
                          encoding="utf-8")
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8") + "\n[fallback]\nkind = \"command\"\ntimeout = 10.0\n"
                        f"command = {json.dumps([sys.executable, str(script), str(calls)])}\n", encoding="utf-8")
        ask = "stop when next_cursor is empty"
        out = self.run_cli(*self.base, "route", "--json", "--receipt", str(self.file), ask)
        result, data = json.loads(out.stdout), json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(calls.read_text(encoding="utf-8"), "x")
        self.assertTrue(result["selection"])
        self.assertEqual(data["decision"]["sections"], [s for i in result["selection"] for s in i["sections"]])
        self.assertEqual(data["decision"]["context_sha256"], hashlib.sha256(result["contexte"].encode()).hexdigest())

    def test_receipt_describes_the_index_it_was_routed_on(self):
        session = Session(self.lib)
        before, digest = session.receipt(ASK, session.options()), receipt.index_digest

        def reindexed_meanwhile(db):
            card = self.lib / "development/api.md"
            card.write_text(card.read_text(encoding="utf-8") + "\nChanged meanwhile.\n", encoding="utf-8")
            with contextlib.suppress(sqlite3.OperationalError):  # the snapshot still holds the index
                Session(self.lib).index()
            return digest(db)

        with mock.patch.object(receipt, "index_digest", reindexed_meanwhile):
            during = session.receipt(ASK, session.options())
        self.assertEqual(during["index"], before["index"])
        Session(self.lib).index()
        self.assertNotEqual(session.receipt(ASK, session.options())["index"], before["index"])

    def test_receipt_names_the_profile_that_was_applied(self):
        session = Session(self.lib)
        before = session.receipt(ASK, session.options())["profile"]
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        self.assertEqual(session.receipt(ASK, session.options())["profile"], before)
        self.assertEqual(Session(self.lib).receipt(ASK, session.options())["profile"],
                         hashlib.sha256(path.read_bytes()).hexdigest())

    def test_explain_shows_a_late_choice_of_the_second_stage(self):
        extra = "\n".join(f"next_cursor filler line {n}" for n in range(3))
        for n in range(8):
            (self.lib / f"writing/z{n}.md").write_text(f"---\ndescription: \"Note {n}\"\n---\n# Note {n}\n\n{extra}\n",
                                                       encoding="utf-8")
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8") + "\n[fallback]\nkind = \"command\"\ncommand = [\"x\"]\ntop_k = 10\n",
                        encoding="utf-8")
        Session(self.lib).index()

        class Last:
            def choose(self, part, pool):
                return pool[-1]["id"], "chosen"

        session = Session(self.lib)
        session._fallback = Last()
        result = session.route("stop when next_cursor is empty", explain=True)
        clause = result["explain"]["clauses"][0]
        self.assertEqual(clause["how"], "fallback")
        self.assertEqual([r["id"] for r in clause["candidates"] if r["verdict"] == "selected"],
                         [result["selection"][0]["id"]])
        self.assertGreater(len(clause["candidates"]), 5)
        self.assertEqual(set(clause["candidates"][-1]), set(clause["candidates"][0]))

    def test_oversized_or_deep_receipts_are_refused_without_loading_them(self):
        with open(self.file, "wb") as out:
            out.truncate(200_000_000)  # sparse
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ValueError, "too large"):
                receipt.read(self.file)
            self.assertLess(tracemalloc.get_traced_memory()[1], 20_000_000)
        finally:
            tracemalloc.stop()
        self.file.write_text("[" * 900_000, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not a receipt"):
            receipt.read(self.file)

    def test_malformed_receipts_are_refused(self):
        good = self.make(ASK)
        for change in ({"receipt": 2}, {"receipt": True}, {"receipt": 1.0}, {"options": {}}, {"decision": []}, {"request": 3},
                       {"options": {**good["options"], "budget": True}}, {"options": {**good["options"], "budget": 0}},
                       {"options": {**good["options"], "as_of": "now"}}, {"options": {**good["options"], "scopes": [1]}}):
            with self.subTest(change=change):
                self.file.write_text(json.dumps({**good, **change}), encoding="utf-8")
                self.assertEqual(self.replay(ASK)[0], 2)
        self.file.write_text("[]", encoding="utf-8")
        self.assertEqual(self.replay(ASK)[0], 2)


if __name__ == "__main__":
    unittest.main()
