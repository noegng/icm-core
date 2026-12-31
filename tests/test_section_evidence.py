"""Section evidence in lexical routing, including its access boundaries."""

from helpers import LibraryCase
from icm_core.app import Session


def ids(result):
    return [s for hit in result["selection"] for s in hit["sections"]]


class SectionEvidence(LibraryCase):
    def custom(self, *, lead="Address", extra="", private=""):
        root = self.tmp / "books"
        folder = root / "desk"
        folder.mkdir(parents=True)
        (root / "CONTEXT.md").write_text("ROOT", encoding="utf-8")
        (folder / "CONTEXT.md").write_text("PARENT", encoding="utf-8")
        (root / "travel.md").write_text(
            "---\ntags: [boarding, timetable, transit]\n---\n# Airport\n"
            "## Boarding\nShow the pass.\n## Timetable\nCheck the screen.", encoding="utf-8")
        (folder / "office.md").write_text(
            f'---\ndescription: "{lead} client visits."\n{extra}---\n# Reception\n## Calendar\nGUEST',
            encoding="utf-8")
        if private:
            (root / "icm.toml").write_text(f'private = ["{private}"]\n', encoding="utf-8")
        session = Session(root, backend="lexical")
        session.index()
        return session

    def test_pagination_not_rotation(self):
        session = self.session()
        pagination = "development/api.md#1"
        versioning = "development/api.md#0"
        secrets = "development/security/secrets.md#0"
        self.assertEqual(ids(session.route("How should I handle pagination?")), [pagination])
        self.assertEqual(ids(session.route("How should I handle this?")), [])
        self.assertCountEqual(ids(session.route("How should I handle pagination and versioning?")),
                              [pagination, versioning])
        for q in ("Rotation des secrets", "A token leaked in the logs", "How should I handle secrets?"):
            with self.subTest(q=q):
                self.assertEqual(ids(session.route(q)), [secrets])

    def test_specific_heading_and_shared_tags(self):
        s = self.custom()
        self.assertEqual(ids(s.route("Boarding")), ["travel.md#0"])
        self.assertEqual(ids(s.route("Timetable")), ["travel.md#1"])
        for q in ("Airport", "transit", "boarding and timetable", "boarding timetable"):
            self.assertCountEqual(ids(s.route(q)), ["travel.md#0", "travel.md#1"])

    def test_verb_is_not_a_global_stop_word(self):
        s = self.custom()
        z = s.route("How do we address boarding?", explain=True)
        self.assertEqual(ids(z), ["travel.md#0"])
        self.assertNotIn("GUEST", z["contexte"])
        self.assertEqual(z["contexte"].count("ROOT"), 1)
        self.assertEqual(s.route("How do we address boarding?", budget=1)["hors_budget"], ["travel.md#0"])
        for q in ("Address", "visits", "How do we address client visits?", "How do we address transport?"):
            self.assertIn("GUEST", s.route(q)["contexte"])

    def test_french_action_and_two_intents(self):
        s = self.custom(lead="Aborder")
        self.assertEqual(ids(s.route("Comment aborder le boarding ?")), ["travel.md#0"])
        self.assertCountEqual(ids(s.route("Comment aborder le boarding puis les visites client ?")),
                              ["travel.md#0", "desk/office.md#0"])

    def test_explicit_tag_survives_even_when_repeated_in_description(self):
        s = self.custom(extra="tags: [address]\n")
        self.assertIn("GUEST", s.route("How do we address boarding?")["contexte"])

    def test_protected_parent_stays_blocked(self):
        s = self.custom(private="desk/CONTEXT.md")
        for budget in (1, 2000):
            z = s.route("How do we address boarding?", explain=True, budget=budget)
            self.assertTrue(z.get("blocked"))
            self.assertFalse(z["contexte"] or z["selection"] or z["hors_budget"])
            self.assertNotIn("desk", str(z))
            self.assertNotIn("explain", z)
        self.assertIn("PARENT", s.route("client visits", include_private=True)["contexte"])

    def test_private_card_cannot_compete_with_a_public_heading(self):
        s = self.custom(private="desk/")
        z = s.route("How do we address boarding?", explain=True)
        self.assertEqual(ids(z), ["travel.md#0"])
        self.assertNotIn("desk/", str(z))
        self.assertNotIn("GUEST", str(z))

    def test_dependency_bundle_precedes_heading_evidence(self):
        s = self.custom(extra="required_for: [boarding]\n", private="desk/CONTEXT.md")
        self.assertTrue(s.route("How do we address boarding?").get("blocked"))
        z = s.route("How do we address boarding?", include_private=True)
        self.assertEqual(ids(z), ["desk/office.md#0"])
        self.assertEqual(z["contexte"].count("PARENT"), 1)

    def test_action_in_text_and_explicit_trigger_survive(self):
        s = self.custom(extra="triggers: [address]\n")
        q = "How do we address boarding?"
        self.assertIn("GUEST", s.route(q)["contexte"])
        card = s.library / "desk/office.md"
        text = card.read_text(encoding="utf-8").replace("triggers: [address]\n", "")
        card.write_text(text + "\nAddress the envelope.", encoding="utf-8")
        s.index()
        self.assertIn("GUEST", s.route(q)["contexte"])

    def test_shared_heading_keeps_both_and_negation_still_applies(self):
        s = self.custom()
        card = s.library / "travel.md"
        card.write_text("# Airport\n## Boarding zones\nFirst\n## Boarding times\nSecond", encoding="utf-8")
        s.index()
        self.assertCountEqual(ids(s.route("Boarding")), ["travel.md#0", "travel.md#1"])
        self.assertEqual(ids(s.route('Ignore "Airport". Show client visits.')), ["desk/office.md#0"])
        self.assertEqual(ids(s.route('Ignore "Reception". Show boarding zones.')), ["travel.md#0"])

    def test_sibling_body_carries_a_limit(self):
        s = self.custom()
        (s.library / "billing.md").write_text(
            "---\ntags: [refund]\n---\n# Billing\n## Refund\nWithin 30 days.\n"
            "## Exceptions\nNever refund gift cards.", encoding="utf-8")
        s.index()
        for q in ("Can I refund gift cards?", "Refund"):
            with self.subTest(q=q):
                self.assertIn("Never refund gift cards.", s.route(q)["contexte"])

    def test_specific_actions_still_carry_meaning_in_a_description(self):
        for verb in ("Deploy", "Arrange", "Organize"):
            with self.subTest(verb=verb):
                root = self.tmp / verb
                root.mkdir()
                (root / "CONTEXT.md").write_text("ROOT", encoding="utf-8")
                card = root / "action.md"
                card.write_text(
                    f'---\ndescription: "{verb} the service to production."\n---\n'
                    '# Release\n## Rollout\nUse the green cluster.', encoding="utf-8")
                (root / "database.md").write_text(
                    "# Backups\n## Database\nTake a dump first.", encoding="utf-8")
                s = Session(root, backend="lexical")
                s.index()
                for obj in ("this", "the database"):
                    self.assertIn("green cluster", s.route(f"How do I {verb.lower()} {obj}?")["contexte"])

    def test_refining_a_public_match_does_not_add_a_private_hint(self):
        s = self.custom(lead="Manage", private="hidden.md")
        q = "How can I manage this?"
        before = s.route(q, explain=True)
        self.assertEqual(before["incertain"], [q])
        card = (s.library / "desk/office.md").read_text(encoding="utf-8")
        (s.library / "hidden.md").write_text(card.replace("GUEST", "CANARY"), encoding="utf-8")
        s.index()
        after = s.route(q, explain=True)
        self.assertEqual(after["incertain"], before["incertain"])
        self.assertNotIn("hidden.md", str(after))
        self.assertNotIn("CANARY", str(after))
