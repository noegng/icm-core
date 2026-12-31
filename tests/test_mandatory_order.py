"""Access checks precede any early exit from the card budget loop."""
from helpers import LibraryCase
from icm_core.app import Session


class MandatoryOrder(LibraryCase):
    index = False

    def test_command_is_its_own_supplement(self):
        root = self.tmp / "cards"
        folder = root / "limited"
        folder.mkdir(parents=True)
        (root / "CONTEXT.md").write_text("# Root\n\nROOT", encoding="utf-8")
        (root / "report.md").write_text("# Cedar Report\n\n## Guide\n\nPUBLIC", encoding="utf-8")
        (folder / "CONTEXT.md").write_text("# Internal\n\nPARENT_RULE", encoding="utf-8")
        (folder / "note.md").write_text(
            "---\ncommand: /audit\n---\n# Ledger\n\n## Guide\n\nCOMMAND_RULE", encoding="utf-8")
        (root / "icm.toml").write_text(
            'private = ["limited/CONTEXT.md"]\n[[supplements]]\nid = "limited/note.md#0"\ncommands = ["/audit"]\n',
            encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        query = "/audit Cedar Report"
        for budget in (1, 2000):
            denied = s.route(query, budget=budget, explain=True)
            self.assertTrue(denied.get("blocked"))
            self.assertEqual((denied["contexte"], denied["selection"], denied["tokens"]), ("", [], 0))
            self.assertNotIn("limited", str(denied))
        allowed = s.route(query, include_private=True)
        self.assertEqual(allowed["selection"][0]["command"], "/audit")
        for marker in ("PARENT_RULE", "COMMAND_RULE", "PUBLIC"):
            self.assertEqual(allowed["contexte"].count(marker), 1)
        small = s.route(query, include_private=True, budget=1)
        self.assertEqual(small["hors_budget"], ["limited/note.md#0"])

    def test_command_before_hidden_supplement(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "a.md").write_text(
            "---\ncommand: /audit\n---\n# Ledger\n\n## Guide\n\nPUBLIC" + " guide" * 50,
            encoding="utf-8")
        hidden = root / "limited"
        hidden.mkdir()
        (hidden / "CONTEXT.md").write_text("# Internal\n\nPARENT", encoding="utf-8")
        (hidden / "note.md").write_text("# Other\n\n## First\n\nONE\n\n## Second\n\nTWO", encoding="utf-8")
        for prefix in ("limited/", "limited/CONTEXT.md", "limited/note.md#1"):
            with self.subTest(prefix=prefix):
                (root / "icm.toml").write_text(
                    f'private = ["{prefix}"]\n[[supplements]]\nid = "limited/note.md#0"\ncommands = ["/audit"]\n',
                    encoding="utf-8")
                s = Session(root, backend="lexical")
                s.index()
                for budget in (1, 2000):
                    result = s.route("/audit", budget=budget, explain=True)
                    self.assertTrue(result.get("blocked"))
                    self.assertEqual(result["hors_budget"], [])
                    self.assertEqual(result["contexte"], "")
                self.assertIn("TWO", s.route("/audit", include_private=True)["contexte"])

    def test_weak_pin_with_another_required_card(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text(
            '---\nrequired_for: ["ledger"]\n---\n# Root\n\nRULE', encoding="utf-8")
        (root / "a.md").write_text(
            '---\nrequired_for: ["ledger"]\n---\n# Ledger\n\nPUBLIC', encoding="utf-8")
        (root / "extra.md").write_text("# Appendix\n\nEXTRA", encoding="utf-8")
        (root / "icm.toml").write_text(
            'private = ["extra.md"]\n[[scoped_pins]]\nscope = "CONTEXT.md"\n'
            'pin = "extra.md#0"\npattern = " other "\nweak_pattern = " ledger "\n', encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        self.assertIn("EXTRA", s.route("ledger", include_private=True)["contexte"])
        self.assertTrue(s.route("ledger").get("blocked"))

    def test_receipt_distinguishes_blocked_from_empty(self):
        from icm_core import receipt

        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "extra.md").write_text(
            '---\nrequired_for: ["ledger"]\n---\n# Appendix\n\nEXTRA', encoding="utf-8")
        (root / "icm.toml").write_text('private = ["extra.md"]\n', encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        empty = s.receipt("xylophone", s.options())
        blocked = s.receipt("ledger", s.options())
        self.assertNotIn("blocked", empty["decision"])
        self.assertEqual(receipt.compare(empty, blocked)["changed_decision"], ["blocked"])

    def test_unreached_ranked_card_does_not_replace_budget_warning(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "a.md").write_text(
            '---\nrequired_for: ["ledger"]\n---\n# Ledger\n\nPUBLIC' + " quartz" * 200,
            encoding="utf-8")
        notes = root / "notes"
        notes.mkdir()
        (notes / "CONTEXT.md").write_text("# Notes\n\nPARENT", encoding="utf-8")
        (notes / "b.md").write_text(
            '---\ntriggers: ["cedar"]\n---\n# Cedar\n\n## Guide\n\nGUIDE\n\n## Appendix\n\nANNEX',
            encoding="utf-8")
        for prefix in ("notes/CONTEXT.md", "notes/b.md#1"):
            with self.subTest(prefix=prefix):
                (root / "icm.toml").write_text(f'private = ["{prefix}"]\n', encoding="utf-8")
                s = Session(root, backend="lexical")
                s.index()
                q = "Ledger. Cedar."
                small = s.route(q, budget=100)
                self.assertEqual(small["hors_budget"], ["a.md#0"])
                self.assertEqual(small["incertain"], [s.profile.messages["required_over_budget"]])
                self.assertFalse(small["contexte"])
                self.assertFalse(small.get("blocked"))
                self.assertTrue(s.route(q, budget=2000).get("blocked"))
                self.assertIn("ANNEX", s.route(q, budget=2000, include_private=True)["contexte"])

    def test_ranking_cannot_demote_an_obligation(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "command.md").write_text(
            "---\ncommand: /audit\n---\n# Audit\n\n## Procedure\n\nPUBLIC" + " quartz" * 200,
            encoding="utf-8")
        notes = root / "notes"
        notes.mkdir()
        (notes / "CONTEXT.md").write_text(
            '---\nrequired_for: ["ledger"]\n---\n# Notes\n\nPARENT', encoding="utf-8")
        (notes / "b.md").write_text(
            '---\nrequired_for: ["/audit", "birch"]\ntriggers: ["cedar"]\n---\n'
            '# Cedar\n\n## Guide\n\nONE\n\n## Annex\n\nTWO', encoding="utf-8")
        for atlas in ("false", "true"):
            (root / "icm.toml").write_text(
                f'private = ["notes/b.md#1"]\natlas3 = {atlas}\n', encoding="utf-8")
            s = Session(root, backend="lexical")
            s.index()
            for query in ("/audit ledger", "/audit ledger cedar", "/audit Birch.",
                          "/audit Birch. cedar.", "/audit cedar. Birch."):
                with self.subTest(atlas=atlas, query=query):
                    for budget in (100, 5000):
                        result = s.route(query, budget=budget, explain=True)
                        self.assertTrue(result.get("blocked"))
                        self.assertEqual(result["hors_budget"], [])
                        self.assertEqual(result["contexte"], "")
                    allowed = s.route(query, budget=5000, include_private=True)
                    self.assertIn("TWO", allowed["contexte"])
            optional = s.route("/audit cedar.", budget=100)
            self.assertFalse(optional.get("blocked"))
            self.assertEqual(optional["hors_budget"], ["command.md#0"])

    def test_allowed_duplicate_keeps_public_ranking_and_budget(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "b.md").write_text(
            '---\nrequired_for: ["birch"]\ntriggers: ["cedar"]\n---\n'
            '# Cedar\n\n## Guide\n\nONE' + ' quartz' * 200, encoding="utf-8")
        (root / "c.md").write_text(
            '---\ntriggers: ["willow"]\n---\n# Willow\n\n## Guide\n\nOTHER', encoding="utf-8")
        (root / "icm.toml").write_text('private = ["unrelated/"]\n', encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        for private in (False, True):
            with self.subTest(include_private=private):
                q = "cedar. Birch. willow"
                small = s.route(q, budget=60, include_private=private)
                self.assertEqual(small["hors_budget"], ["b.md#0"])
                self.assertIn("OTHER", small["contexte"])
                full = s.route(q, budget=5000, include_private=private)
                self.assertNotIn("required", full["selection"][0])
                self.assertIn("ONE", full["contexte"])

    def test_atlas_cannot_remove_a_required_modes_access_check(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "x.md").write_text(
            '---\ncommand: /audit\nrequired_for: ["birch"]\ntriggers: ["cedar"]\n---\n'
            '# Cedar\n\n## Guide\n\nONE', encoding="utf-8")
        vault = root / "vault"
        vault.mkdir()
        (vault / "CONTEXT.md").write_text(
            '---\nrequired_for: ["incident"]\n---\n# Notes\n\nRULE', encoding="utf-8")
        (vault / "extra.md").write_text(
            '---\nrequired_for: ["/audit"]\n---\n# Extra\n\n## Appendix\n\nTWO', encoding="utf-8")
        (root / "icm.toml").write_text('atlas3 = true\nprivate = ["vault/extra.md"]\n', encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        for phrase in ("Cedar is excluded", "Ignore cedar", "Do not use cedar"):
            with self.subTest(phrase=phrase):
                q = f"incident. {phrase}. Birch."
                self.assertTrue(s.route(q, explain=True).get("blocked"))
                self.assertFalse(s.route(q, include_private=True).get("blocked"))
                self.assertFalse(s.route(f"{phrase}. Birch.").get("blocked"))
                self.assertFalse(s.route(f"incident. {phrase}.").get("blocked"))
