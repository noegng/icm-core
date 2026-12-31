"""Lifecycle: what is not in force never reaches an agent as current, by any path."""

import json
import sys
import unittest
from unittest import mock

from helpers import CASES, LibraryCase
from icm_core import lifecycle
from icm_core.app import Session
from icm_core.hooks import prepare
from icm_core.library import scan
from icm_core.mcp_server import Server
from icm_core.profile import Profile, ProfileError
from icm_core.text import words

OLD = "development/api-v1.md"
ASK = "How should I paginate this list endpoint?"


def card(title, body, **front):
    lines = [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()]
    return "---\n" + "\n".join(lines) + f"\n---\n# {title}\n\n## Rule\n\n{body}\n"


class Lifecycle(LibraryCase):
    index = False

    def put(self, path, title="HTTP APIs, first edition", body="Paginate with page numbers.", **front):
        front = {"description": "Paginate a list endpoint.", "tags": ["paginate", "endpoint", "list"], **front}
        target = self.lib / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(card(title, body, **front), encoding="utf-8")

    def reindex(self, **kw):
        session = Session(self.lib, backend="lexical", **kw)
        session.index()
        return session

    def profile(self, keys, tables):
        path = self.lib / "icm.toml"
        path.write_text(f"{keys}\n{path.read_text(encoding='utf-8')}\n{tables}\n", encoding="utf-8")

    def paths(self, result):
        return {i["id"].split("#")[0] for i in result["selection"]}

    # -- compatibility -----------------------------------------------------
    def test_without_metadata_nothing_changes(self):
        records, _ = scan(self.lib, words)
        self.assertFalse([k for k, r in records.items() if "lifecycle" in r])
        session = self.reindex()
        for query in CASES:
            plain = session.route(query)
            self.assertNotIn("withheld", plain)
            self.assertFalse([i for i in plain["selection"] if "lifecycle" in i])
            for options in ({"history": True}, {"as_of": "1999-01-01"}, {"scopes": ["anything"]}):
                with self.subTest(query=query, options=options):
                    self.assertEqual(session.route(query, **options), plain)

    def test_unknown_values_keep_the_card_and_are_reported(self):
        for front in ({"status": "draft"}, {"status": "archivd"}, {"valid_until": "2025-13-01"},
                      {"valid_from": "2026-05-01", "valid_until": "2026-01-01"}, {"superseded_by": ["x"]}):
            with self.subTest(front=front):
                self.put(OLD, **front)
                session = self.reindex()
                self.assertIn(OLD, self.paths(session.route(ASK)))
                self.assertIn("lifecycle fields Core ignores", self.run_cli("--library", str(self.lib), "check").stdout)

    # -- eligibility before everything else ---------------------------------
    def test_cards_not_in_force_are_never_served(self):
        for front, reason in (({"status": "superseded"}, "superseded"), ({"status": "rejected"}, "rejected"),
                              ({"status": "archived"}, "archived"), ({"valid_until": "2020-01-01"}, "expired"),
                              ({"status": "active", "valid_until": "2020-01-01"}, "expired"),
                              ({"valid_from": "2999-01-01"}, "not_yet_valid")):
            with self.subTest(front=front):
                self.put(OLD, required_for=["list endpoint"], command="/old", intents=["the listing never stops growing"],
                         **front)
                session = self.reindex()
                self.assertIn({"id": OLD + "#0", "reason": reason}, session.route(ASK)["withheld"])
                for query in (ASK, "/old", "/help", "the listing never stops growing", "page numbers"):
                    result = session.route(query)
                    self.assertNotIn(OLD, self.paths(result))
                    self.assertNotIn("page numbers", result["contexte"].lower())
                    self.assertNotIn("/old", result["contexte"])
                self.assertNotIn("page numbers", json.dumps(prepare(ASK, session)))
                self.assertNotIn(OLD, self.run_cli("--library", str(self.lib), "search", ASK).stdout)

    def test_retired_cards_do_not_move_a_single_score(self):
        self.profile("hint_on_miss = true", "[auto_weak]\nenabled = true\nshare = 0.2\n[[scoped_pins]]\n"
                     f"scope = \"operations/\"\npin = \"{OLD}#0\"\npattern = ' deploy '")
        self.reindex()
        queries = [*CASES, "pagination cursor", "release checklist", "rollback the deploy", "who rotates the token"]
        before = [Session(self.lib).route(q, withheld=False) for q in queries]
        for n, folder in enumerate(("development", "operations", "writing", "development/testing")):
            for status in ("superseded", "rejected", "archived"):
                self.put(f"{folder}/zz-{n}-{status}.md", f"Deploy release token API {n}", "deploy release endpoint token " * 9,
                         status=status, tags=["deploy", "release", "endpoint", "token", "flaky"])
        self.put(OLD, status="superseded")
        after = self.reindex()
        self.assertEqual([after.route(q, withheld=False) for q in queries], before)

    def test_fallback_stage_never_sees_a_retired_card(self):
        log = self.tmp / "seen.json"
        script = self.tmp / "stage.py"
        script.write_text("import json,sys\nd=json.load(sys.stdin)\nopen(sys.argv[1],'a').write(json.dumps(d))\n"
                          "print(json.dumps({'choice': d['allowed'][0]}))\n", encoding="utf-8")
        self.profile("hint_on_miss = true", "[fallback]\nkind = \"command\"\n"
                     f"command = {json.dumps([sys.executable, str(script), str(log)])}\ntimeout = 10.0")
        self.put(OLD, tags=["zebra"], body="A cursor goes here.", status="superseded")
        result = self.reindex().route("where does the cursor go")
        self.assertTrue(log.is_file())
        self.assertNotIn(OLD, log.read_text(encoding="utf-8"))
        self.assertNotIn(OLD, json.dumps({k: v for k, v in result.items() if k != "withheld"}))

    def test_folder_status_retires_what_is_moved_into_it(self):
        self.put("development/archive/api.md", status="active")
        (self.lib / "development/archive/CONTEXT.md").write_text(
            "---\nstatus: archived\nrequired_for: [\"endpoint\"]\n---\n# Archive\n\nARCHIVE RULE.\n", encoding="utf-8")
        session = self.reindex()
        result = session.route(ASK)
        self.assertEqual(self.paths(result), {"development/api.md"})
        self.assertNotIn("ARCHIVE RULE", result["contexte"])
        self.assertIn("(archived)", (self.lib / "development/INDEX.md").read_text(encoding="utf-8"))
        self.assertIn("development/archive/api.md", self.paths(session.route(ASK, history=True)))

    def test_new_card_can_take_over_a_retired_command(self):
        old = self.lib / "operations/incident.md"
        text = old.read_text(encoding="utf-8")
        self.put("operations/a-new.md", "New postmortem", "Write it within a day.", command="/postmortem")
        with self.assertRaisesRegex(ValueError, "Ambiguous command"):
            self.reindex()
        old.write_text(text.replace("---\n", "---\nstatus: superseded\nsuperseded_by: operations/a-new.md\n", 1),
                       encoding="utf-8")
        session = self.reindex()
        for options in ({}, {"history": True}):
            self.assertEqual(session.route("/postmortem", **options)["selection"][0]["id"], "operations/a-new.md#0")

    def test_a_retired_manual_card_stays_manual_once_its_command_moved(self):
        (self.lib / "operations/incident.md").unlink()
        self.put("operations/old.md", "Postmortem", "Old way.", status="superseded", triggers=["/postmortem"],
                 tags=["postmortem"])
        self.put("operations/new.md", "Review", "New way.", command="/postmortem", tags=["review"], description="Review.")
        session = self.reindex()
        self.assertNotIn("operations/old.md", self.paths(session.route("postmortem", history=True)))
        self.assertEqual(self.paths(session.route("/postmortem", history=True)), {"operations/new.md"})

    def test_empty_inherited_window_does_not_claim_a_command(self):
        self.put("archive/CONTEXT.md", valid_until="2025-06-30")
        self.put("archive/report.md", command="/report", valid_from="2025-07-01")
        self.put("operations/report.md", command="/report")
        session = self.reindex()
        self.assertEqual(self.paths(session.route("/report", as_of="2025-07-01")), {"operations/report.md"})

        # A single shared day still makes the command ambiguous.
        self.put("archive/report.md", command="/report", valid_from="2025-06-30")
        with self.assertRaisesRegex(ValueError, "Ambiguous command"):
            self.reindex()

    def test_successive_cards_share_a_command_when_their_dates_do_not_meet(self):
        (self.lib / "operations/incident.md").unlink()
        self.put("operations/a.md", "Review 1", "First way.", command="/postmortem", valid_until="2025-06-30")
        self.put("operations/b.md", "Review 2", "Second way.", command="/postmortem", valid_from="2025-07-01")
        session = self.reindex()
        for options, path in (({}, "b"), ({"as_of": "2025-06-30"}, "a"), ({"as_of": "2025-07-01"}, "b"),
                              ({"history": True}, "b"), ({"history": True, "as_of": "2025-01-01"}, "a")):
            with self.subTest(options=options):
                self.assertEqual(self.paths(session.route("/postmortem", **options)), {f"operations/{path}.md"})
        self.put("operations/c.md", "Review 3", "Third way.", command="/postmortem", valid_from="2025-01-01",
                 valid_until="2025-07-31")
        for start, end in (("2025-01-01", "2025-07-31"), ("2025-06-30", None), (None, None)):
            with self.subTest(start=start, end=end), self.assertRaisesRegex(ValueError, "Ambiguous command"):
                dates = {k: v for k, v in (("valid_from", start), ("valid_until", end)) if v}
                self.put("operations/c.md", "Review 3", "Third way.", command="/postmortem", **dates)
                self.reindex()

    # -- history, dates, scope -----------------------------------------------
    def test_history_is_explicit_and_marked(self):
        self.put(OLD, status="superseded", valid_until="2025-06-30", superseded_by="development/api.md",
                 description="First edition.", tags=["endpoint"], body="Use page numbers.")
        session = self.reindex()
        result = session.route(ASK, history=True)
        self.assertLessEqual({OLD, "development/api.md"}, self.paths(result))
        self.assertIn("[HISTORY, not in force: superseded · valid until 2025-06-30 · replaced by development/api.md]",
                      result["contexte"])
        life = next(i["lifecycle"] for i in result["selection"] if i["id"].startswith(OLD))
        self.assertEqual((life["status"], life["current"]), ("superseded", False))
        self.assertNotIn("HISTORY", result["contexte"].split("### development/api.md")[1])

    def test_point_in_time(self):
        self.put(OLD, status="superseded", valid_from="2024-01-01", valid_until="2025-06-30",
                 superseded_by="development/api-v2.md")
        self.put("development/api-v2.md", "HTTP APIs, second edition", "Paginate with cursors.", valid_from="2025-07-01")
        self.put("development/never.md", "HTTP APIs, refused", "Paginate by day.", status="rejected",
                 valid_from="2024-01-01", valid_until="2029-01-01")
        session = self.reindex()
        for day, expected in (("2025-06-30", {OLD}), ("2025-07-01", {"development/api-v2.md"}), ("2023-12-31", set())):
            with self.subTest(day=day):
                got = self.paths(session.route(ASK, as_of=day)) & {OLD, "development/api-v2.md", "development/never.md"}
                self.assertEqual(got, expected)
        self.assertIn("in force on 2025-06-30, superseded since", session.route(ASK, as_of="2025-06-30")["contexte"])
        # "Today" never revives a retired card, whatever its window says.
        self.put(OLD, status="superseded", valid_until="2999-01-01")
        self.assertNotIn(OLD, self.paths(self.reindex().route(ASK)))

    def test_scope_filters_only_when_asked_and_is_shown_otherwise(self):
        self.put(OLD, applies_to=["Équipe Billing"])
        session = self.reindex()
        free = session.route(ASK)
        self.assertIn("[applies only to Équipe Billing]", free["contexte"])
        self.assertIn(OLD, self.paths(session.route(ASK, scopes=["equipe  billing"])))
        other = session.route(ASK, scopes=["search"], history=True)
        self.assertNotIn(OLD, self.paths(other))
        self.assertIn({"id": OLD + "#0", "reason": "out_of_scope"}, other["withheld"])
        self.assertIn("development/api.md", self.paths(other))  # undeclared scope: kept

    def test_overdue_review_warns_without_hiding(self):
        self.put(OLD, status="active", review_by="2020-01-01")
        result = self.reindex().route(ASK)
        self.assertIn(OLD, self.paths(result))
        self.assertIn("[review due since 2020-01-01, verify first]", result["contexte"])

    def test_selection_modes(self):
        self.put(OLD, valid_until="2020-01-01")
        self.put("development/dead.md", "HTTP APIs, refused", "Paginate by day.", status="rejected")
        both = {OLD, "development/dead.md"}
        for mode, expected in (("off", both), ("archive", {OLD}), ("dated", set())):
            with self.subTest(mode=mode):
                (self.lib / "icm.toml").write_text(f'private = ["personal/"]\n[lifecycle]\nselection = "{mode}"\n')
                self.assertEqual(self.paths(self.reindex().route(ASK)) & both, expected)
        for bad in ({"lifecycle": {"selection": "maybe"}}, {"lifecycle": {"x": 1}}, {"lifecycle": []}):
            with self.assertRaises(ProfileError):
                Profile(bad)

    def test_selection_off_ignores_every_field_everywhere(self):
        self.put(OLD, status="superseded", applies_to=["billing"], superseded_by="development/api.md")
        (self.lib / "icm.toml").write_text('private = ["personal/"]\n[lifecycle]\nselection = "off"\n', encoding="utf-8")
        session = self.reindex()
        server = Server(session)
        result = session.route(ASK, scopes=["search"])
        self.assertIn(OLD, self.paths(result))
        self.assertNotIn("withheld", result)
        found = server.call("icm_search", {"query": ASK, "scopes": ["search"]})["results"]
        self.assertIn(OLD + "#0", [r["id"] for r in found])
        self.assertFalse([r for r in found if "lifecycle" in r])
        self.assertNotIn("lifecycle", server.call("icm_read_section", {"id": OLD + "#0"}))
        # An explicit date still applies the fields.
        self.assertNotIn(OLD, self.paths(session.route(ASK, as_of="2026-01-01")))

    # -- confidentiality and negation come first -------------------------------
    def test_history_never_opens_private_cards(self):
        hidden = "personal/pagination.md"
        self.put(hidden, "Secret pagination", "SECRET BODY", status="superseded")
        self.put(OLD, status="superseded", superseded_by=hidden)
        session = self.reindex()
        server = Server(session)
        for options in ({}, {"history": True}, {"as_of": "2020-01-01"}, {"history": True, "scopes": ["x"]}):
            with self.subTest(options=options):
                text = json.dumps(session.route(ASK, explain=True, **options), ensure_ascii=False)
                self.assertNotIn("personal/", text)
                self.assertNotIn("SECRET", text)
        self.assertNotIn("personal/", json.dumps(server.call("icm_search", {"query": ASK, "include_history": True})))
        self.assertNotIn("personal/", json.dumps(server.call("icm_read_section", {"id": OLD + "#0"})))
        self.assertIn("SECRET", session.route(ASK, include_private=True, history=True)["contexte"])

    def test_a_private_replacement_is_never_named_however_it_is_written(self):
        self.put("personal/secret.md", "Secret pagination", "SECRET BODY")
        for target in (" personal/secret.md", "./personal/secret.md", "development/../personal/secret.md",
                       "personal//secret.md", "Personal/secret.md", "%70ersonal/secret.md", "/personal/secret.md",
                       "personal\\secret.md", "personal"):
            with self.subTest(target=target):
                self.put(OLD, status="superseded", superseded_by=target)
                session = self.reindex()
                server = Server(session)
                shown = [session.route(ASK, explain=True), session.route(ASK, explain=True, history=True),
                         server.call("icm_search", {"query": ASK, "include_history": True}),
                         server.call("icm_read_section", {"id": OLD + "#0"})]
                text = json.dumps(shown, ensure_ascii=False).casefold()
                self.assertIn(OLD, text)
                self.assertFalse([w for w in ("personal", "%70ersonal", "secret.md") if w in text], text)
                # An index written before paths were checked still holds the raw value.
                life = {"status": "superseded", "superseded_by": target}
                self.assertEqual(lifecycle.successor(life, ("personal/",)), "")

    def test_declared_paths_are_normalised_or_reported(self):
        for name in ("superseded_by", "supersedes", "depends_on"):
            for value, kept in ((" ./development//api.md ", "development/api.md"), ("development/api.md#1", "development/api.md#1"),
                                ("../api.md", None), ("a/../api.md", None), ("/api.md", None), ("a\\api.md", None),
                                ("c:/api.md", None), (".", None)):
                with self.subTest(name=name, value=value):
                    life = lifecycle.parse({name: value if name == "superseded_by" else [value]})
                    self.assertEqual(life.get(name), kept if name == "superseded_by" or kept is None else [kept])
                    self.assertEqual(life.get("problems"), None if kept else [name])

    def test_negation_applies_to_history_and_to_the_withheld_list(self):
        self.put("operations/old-incident.md", "Endpoint outage", "Page everyone.", status="archived",
                 description="Endpoint outage", tags=["endpoint", "regression"])
        session = self.reindex()
        ask = "Fix the endpoint regression"
        self.assertIn("operations/old-incident.md", self.paths(session.route(ask, history=True)))
        self.assertIn("withheld", session.route(ask))
        for options in ({}, {"history": True}):
            with self.subTest(options=options):
                self.assertNotIn("operations/", json.dumps(session.route(ask + ", this is not an incident", **options)))

    # -- interfaces -------------------------------------------------------------
    def test_mcp_options(self):
        self.put(OLD, status="superseded", valid_until="2025-06-30")
        server = Server(self.reindex())

        def call(name, **args):
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": name, "arguments": args}})["result"]
            return reply["isError"], reply.get("structuredContent") or reply["content"][0]["text"]

        self.assertNotIn(OLD, json.dumps(call("icm_search", query=ASK)[1]))
        self.assertIn(OLD, json.dumps(call("icm_search", query=ASK, include_history=True)[1]))
        self.assertIn(OLD, json.dumps(call("icm_route", query=ASK, as_of="2025-01-01")[1]["selection"]))
        failed, read = call("icm_read_section", id=OLD + "#0")
        self.assertFalse(failed)
        self.assertEqual((read["lifecycle"]["status"], read["lifecycle"]["current"]), ("superseded", False))
        for bad in ({"as_of": "yesterday"}, {"as_of": 3}, {"scopes": "x"}, {"scopes": [1]}, {"include_history": "yes"},
                    {"scopes": ["a"] * 21}):
            with self.subTest(bad=bad):
                self.assertTrue(call("icm_route", query=ASK, **bad)[0])

    def test_reading_a_section_builds_no_router(self):
        self.put(OLD, status="superseded")
        session = self.reindex()
        with mock.patch("icm_core.app.Router", side_effect=AssertionError("router built")):
            read = Server(session).call("icm_read_section", {"id": OLD + "#0"})
        self.assertFalse(read["lifecycle"]["current"])
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8").replace('"personal/"', '"personal/", "writing/"'), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "private prefixes"):  # the policy check stays
            Server(session).call("icm_read_section", {"id": OLD + "#0"})

    def test_cli_options(self):
        self.put(OLD, status="superseded", superseded_by="development/api.md")
        self.reindex()
        base = ("--library", str(self.lib))
        self.assertIn(f"Withheld: {OLD}#0 (superseded), replaced by development/api.md",
                      self.run_cli(*base, "route", ASK).stdout)
        self.assertIn("HISTORY", self.run_cli(*base, "route", "--history", ASK).stdout)
        self.assertEqual(self.run_cli(*base, "route", "--as-of", "2025-02-30", ASK, check=False).returncode, 2)

    def test_retired_cards_do_not_shape_compiled_metadata(self):
        from icm_core import enrich
        self.reindex()
        base = ("--library", str(self.lib))
        self.run_cli(*base, "distill", "development/api.md#0", "clients", "break", "silently")
        self.run_cli(*base, "enrich", "--rebuild")
        art = self.lib / "icm.compiled.json"
        before = json.loads(art.read_text(encoding="utf-8"))["sections"]
        self.put(OLD, status="superseded", body="cursor lists grow stop empty " * 5)
        self.run_cli(*base, "enrich", "--rebuild")
        self.assertEqual(json.loads(art.read_text(encoding="utf-8"))["sections"], before)
        self.assertNotIn(OLD + "#0", enrich.status(self.lib, art.name)["missing"])

    def test_view_is_a_pure_function_of_its_date(self):
        life = lifecycle.parse({"valid_from": "2026-01-01", "valid_until": "2026-01-31"})
        states = [lifecycle.View(as_of=d).reason(life) for d in ("2025-12-31", "2026-01-01", "2026-01-31", "2026-02-01")]
        self.assertEqual(states, ["not_yet_valid", None, None, "expired"])
        for bad in ("2026-1-1", "20260101", "", None):
            with self.assertRaises(ValueError):
                lifecycle.View(as_of=bad)


if __name__ == "__main__":
    unittest.main()
