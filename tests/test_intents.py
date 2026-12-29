"""Lot 1: implicit intents, negative anchors, auto_weak and the routing linter (lexical)."""

import json

from helpers import LibraryCase
from icm_core.app import Session

FLAKY = "development/testing/flaky.md"
INTENTS = ('intents:\n  - "the build goes red at random then green again on rerun"\n'
           '  - "pipeline sometimes fails on the server only"\n')


def add_front(path, extra):
    text = path.read_text(encoding="utf-8")
    head, sep, rest = text.partition("\n---\n")
    path.write_text(head + "\n" + extra.rstrip("\n") + sep + rest, encoding="utf-8")


def ids(result):
    return [item["id"] for item in result["selection"]]


class IntentCase(LibraryCase):
    index = False

    def setUp(self):
        super().setUp()
        add_front(self.lib / FLAKY, INTENTS)

    def route(self, query, **kw):
        session = Session(self.lib)
        session.index()
        return session.route(query, **kw)


class IntentMenu(IntentCase):
    """[intents] menu: a close phrasing is listed with its words, never loaded."""

    QUERY = "everything goes red since yesterday"

    def options(self, menu):
        path = self.lib / "icm.toml"
        self.original = getattr(self, "original", None) or path.read_text(encoding="utf-8")
        path.write_text("hint_on_miss = true\n" + self.original
                        + f"\n[intents]\nmenu = {str(menu).lower()}\n", encoding="utf-8")

    def test_a_close_phrasing_is_listed_and_not_loaded(self):
        self.options(False)
        before = self.route(self.QUERY)
        self.assertEqual((before["selection"], before["suggestions"]), ([], []))
        self.options(True)
        result = self.route(self.QUERY)
        self.assertEqual([s["id"] for s in result["suggestions"]], [FLAKY + "#0"])
        self.assertIn('(e.g. "the build goes red at random', result["suggestions_text"])
        self.assertEqual((result["selection"], result["contexte"], result["incertain"]), ([], "", [self.QUERY]))

    def test_the_menu_stays_within_the_budget(self):
        self.options(True)
        self.assertEqual(self.route(self.QUERY, budget=5)["suggestions"], [])

    def test_private_and_negated_cards_are_not_listed(self):
        self.options(True)
        add_front(self.lib / "personal/preferences.md", 'intents:\n  - "the calendar goes red before my holidays"\n')
        add_front(self.lib / "operations/incident.md", 'intents:\n  - "the status page goes red for our customers"\n')
        result = self.route(self.QUERY)
        self.assertNotIn("personal/", json.dumps(result))
        self.assertIn("operations/incident.md#0", [s["id"] for s in result["suggestions"]])
        listed = self.route("everything goes red since yesterday not an incident")["suggestions"]
        self.assertTrue(listed)
        self.assertFalse([s for s in listed if s["id"].startswith("operations/")])

    def test_a_routed_request_is_unchanged(self):
        query = "How should I paginate this list endpoint?"
        self.options(False)
        before = self.route(query)
        self.options(True)
        self.assertEqual(self.route(query), before)


class LexicalIntents(IntentCase):
    def test_implicit_request_routes_through_an_intent(self):
        result = self.route("my build goes red at random")
        self.assertEqual(ids(result), [FLAKY + "#0"])
        item = result["selection"][0]
        self.assertEqual(item["via"], "intent")
        self.assertIn("goes red", item["intent"])
        self.assertEqual(result["incertain"], [])
        self.assertIn("### development/testing/CONTEXT.md", result["contexte"])  # parents kept

    def test_card_intents_bundle_the_whole_card(self):
        regression = self.lib / "development/testing/regression.md"
        add_front(regression, 'intents:\n  - "something that used to work stopped working again"\n')
        result = self.route("something that used to work stopped working again")
        self.assertEqual(result["selection"][0]["via"], "intent")
        self.assertEqual(result["selection"][0]["sections"],
                         ["development/testing/regression.md#0", "development/testing/regression.md#1"])

    def test_routed_clauses_are_unchanged(self):
        queries = ["How should I paginate this list endpoint?", "quarantine a flaky test",
                   "write a poem about the server", "Draft the release notes"]
        with_intents = [self.route(q) for q in queries]
        (self.lib / FLAKY).write_text((self.lib / FLAKY).read_text(encoding="utf-8").replace(INTENTS, ""),
                                      encoding="utf-8")
        without = [self.route(q) for q in queries]
        self.assertEqual(with_intents, without)

    def test_unrelated_requests_stay_empty(self):
        for query in ("tell me a joke", "what is the weather like today", "random thoughts on gardening"):
            with self.subTest(query=query):
                self.assertEqual(ids(self.route(query)), [])

    def test_negative_anchor_vetoes_an_intent(self):
        (self.lib / "icm.toml").write_text(
            (self.lib / "icm.toml").read_text(encoding="utf-8").replace(
                "[[negation_domains]]",
                '[intents]\nnegative_anchors = ["my build goes red at random"]\n\n[[negation_domains]]'),
            encoding="utf-8")
        self.assertEqual(ids(self.route("my build goes red at random")), [])

    def test_private_cards_are_never_reached_by_intents(self):
        add_front(self.lib / "personal/preferences.md", 'intents:\n  - "orange juice every friday morning"\n')
        self.assertEqual(ids(self.route("orange juice every friday morning")), [])
        self.assertEqual(ids(self.route("orange juice every friday morning", include_private=True)),
                         ["personal/preferences.md#0"])

    def test_negated_domain_is_never_reached_by_intents(self):
        add_front(self.lib / "operations/incident.md", 'intents:\n  - "pager wakes everyone at night"\n')
        self.assertEqual(ids(self.route("pager wakes everyone at night")), ["operations/incident.md#0"])
        self.assertEqual(ids(self.route("pager wakes everyone at night, not an incident")), [])

    def test_trigger_gated_cards_need_their_trigger(self):
        add_front(self.lib / FLAKY, 'triggers: ["ci"]\n')
        self.assertEqual(ids(self.route("my build goes red at random")), [])
        self.assertEqual(ids(self.route("my build goes red at random in ci")), [FLAKY + "#0"])

    def test_two_close_cards_are_left_uncertain(self):
        add_front(self.lib / "development/testing/regression.md",
                  'intents:\n  - "the build goes red at random then green again"\n')
        result = self.route("my build goes red at random")
        self.assertEqual(ids(result), [])
        self.assertEqual(result["incertain"], ["my build goes red at random"])

    def test_invalid_intents_are_refused(self):
        add_front(self.lib / "writing/readme.md", 'intents: "not a list"\n')
        with self.assertRaisesRegex(ValueError, "invalid intents"):
            Session(self.lib).index()


class AutoWeak(LibraryCase):
    index = False

    def setUp(self):
        super().setUp()
        for folder in ("development", "operations", "writing"):
            (self.lib / folder / "checklist.md").write_text(
                f'---\ndescription: "Checklist for {folder}."\ntags: [{folder}-list]\n---\n'
                f"# {folder.title()} checklist\n\n## Steps\n\nFollow the {folder} steps in order.\n",
                encoding="utf-8")

    def route(self, query, enabled):
        profile = self.lib / "icm.toml"
        text = profile.read_text(encoding="utf-8").split("\n[auto_weak]")[0]
        if enabled:
            text = text.replace("[[negation_domains]]", "[auto_weak]\nenabled = true\n\n[[negation_domains]]")
        profile.write_text(text, encoding="utf-8")
        session = Session(self.lib)
        session.index()
        return ids(session.route(query))

    def test_transverse_title_word_alone_no_longer_selects(self):
        self.assertNotEqual(self.route("checklist", enabled=False), [])
        self.assertEqual(self.route("checklist", enabled=True), [])

    def test_tags_stay_strong(self):
        self.assertEqual(self.route("development-list", enabled=True), ["development/checklist.md#0"])

    def test_doctor_lists_candidates(self):
        self.route("checklist", enabled=False)
        proc = self.run_cli("--library", str(self.lib), "doctor", "--routing", "--json")
        texts = [f["text"] for f in json.loads(proc.stdout) if f["area"] == "routing"]
        self.assertTrue(any("auto_weak (off)" in t and "checklist" in t for t in texts), texts)


class RoutingLinter(LibraryCase):
    def test_clean_example_library(self):
        proc = self.run_cli("--library", str(self.lib), "doctor", "--routing", "--json")
        routing = [f for f in json.loads(proc.stdout) if f["area"] == "routing"]
        self.assertGreaterEqual(len(routing), 6)
        self.assertFalse([f for f in routing if f["state"] in ("warning", "error")], routing)

    def test_collision_and_shared_intent_are_reported(self):
        twin = self.lib / "development/testing/flaky-copy.md"
        twin.write_text((self.lib / FLAKY).read_text(encoding="utf-8"), encoding="utf-8")
        for path in (twin, self.lib / FLAKY):
            add_front(path, 'intents:\n  - "red build at random"\n')
        Session(self.lib).index()
        proc = self.run_cli("--library", str(self.lib), "doctor", "--routing", "--json")
        warnings = [f["text"] for f in json.loads(proc.stdout) if f["state"] == "warning"]
        self.assertTrue(any("lexical collision" in w for w in warnings), warnings)
        self.assertTrue(any("shared by several cards" in w for w in warnings), warnings)

    def test_private_text_never_appears(self):
        proc = self.run_cli("--library", str(self.lib), "doctor", "--routing", "--json")
        body = (self.lib / "personal/preferences.md").read_text(encoding="utf-8").split("\n")[-2]
        self.assertNotIn(body.strip(), proc.stdout)


class IntentGuards(IntentCase):
    def test_ambiguous_rule_is_not_bypassed(self):
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "[[negation_domains]]", "[[ambiguous]]\nprefix = \"development/testing/\"\npattern = ' random '\n\n"
            "[[negation_domains]]"), encoding="utf-8")
        self.assertEqual(ids(self.route("my build goes red at random")), [])

    def test_compiled_intents_select_only_their_section(self):
        from icm_core import enrich
        session = Session(self.lib)
        session.index()
        db, router, _ = session.open_router()
        db.close()
        key = "development/api.md#1"
        d = router.docs[key]
        digest = enrich.content_digest(d["path"], d["title"], d["heading"], d["description"], d["body"])
        enrich.dump(self.lib / "icm.compiled.json",
                    {key: {"source_digest": digest, "intents": ["the feed never ends when scrolling"]}}, "test")
        result = self.route("the feed never ends when scrolling")
        self.assertEqual([(s["id"], s["sections"]) for s in result["selection"]], [(key, [key])])

    def test_dated_lessons_never_answer_an_intent(self):
        lesson = self.lib / "development/testing/lesson.md"
        lesson.write_text('---\ndescription: "Lessons."\nintents:\n  - "the screen locked up after the midday break"\n---\n'
                          "# Lessons\n\n## Frozen dashboard (2026-01-02)\n\nRestart the exporter.\n", encoding="utf-8")
        self.assertEqual(ids(self.route("the screen locked up after the midday break")), [])


class NewProfileKeys(LibraryCase):
    index = False

    def test_invalid_values_are_refused(self):
        from icm_core.profile import Profile, ProfileError
        bad = [
            {"hint_on_miss": "yes"}, {"hint_count": 9}, {"compiled": "../out.json"}, {"compiled": "x.txt"},
            {"intents": {"negative_anchors": "joke"}}, {"intents": {"unknown": 1}},
            {"auto_weak": {"share": 0}}, {"auto_weak": {"min_folders": 1}}, {"auto_weak": {"enabled": 1}},
            {"fallback": {"kind": "llm"}}, {"fallback": {"kind": "command"}},
            {"fallback": {"kind": "command", "command": [""]}},
            {"fallback": {"kind": "command", "command": ["x"], "margin": float("nan")}},
            {"fallback": {"kind": "command", "command": ["x"], "timeout": 0}},
            {"fallback": {"kind": "cross-encoder"}}, {"fallback": {"top_k": 11}},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ProfileError):
                Profile(data)
        ok = Profile({"hint_on_miss": True, "auto_weak": {"enabled": True, "share": 1},
                      "intents": {"default_anchors": False, "negative_anchors": ["chit chat"]},
                      "fallback": {"kind": "command", "command": ["x"], "timeout": 1}})
        self.assertEqual(ok.anchors, ("chit chat",))
