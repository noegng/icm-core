import json
import shutil
import unittest

from helpers import LibraryCase
from icm_core import capacity
from icm_core.app import Session


class Capacity(LibraryCase):
    def grow(self, name, words):
        path = self.lib / name
        path.write_text(path.read_text(encoding="utf-8") + "\n" + "rule " * words + "\n", encoding="utf-8")
        Session(self.lib, backend="lexical").index()

    def findings(self):
        proc = self.run_cli("--library", str(self.lib), "doctor", "--json", check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [f for f in json.loads(proc.stdout) if f["area"] == "budget"]

    def test_example_library_fits(self):
        self.assertEqual([f["state"] for f in self.findings()], ["ok"])

    def test_root_rules_that_crowd_out_every_card(self):
        self.grow("CONTEXT.md", 4000)
        lost, heavy = self.findings()
        self.assertEqual((lost["state"], heavy["state"]), ("warning", "warning"))
        self.assertIn("can never be returned", lost["text"])
        self.assertIn("CONTEXT.md rules use up to", heavy["text"])
        self.assertTrue(lost["fix"] and heavy["fix"])

    def test_heavy_rules_warn_before_any_card_is_lost(self):
        self.grow("CONTEXT.md", 900)
        (only,) = self.findings()
        self.assertEqual(only["state"], "warning")
        self.assertIn("CONTEXT.md rules use up to", only["text"])

    def test_one_long_card_is_named_alone(self):
        self.grow("development/api.md", 4000)
        (only,) = self.findings()
        self.assertIn("development/api.md#", only["text"])
        self.assertNotIn("writing/", only["text"])

    def test_private_cards_are_counted_not_named(self):
        self.grow("personal/preferences.md", 4000)
        (only,) = self.findings()
        self.assertIn("1 private", only["text"])
        self.assertNotIn("personal", only["text"])

    def library(self, budget=500, **files):
        """A small library of its own; file names use __ for folders."""
        root = self.tmp / "small"
        root.mkdir()
        (root / "icm.toml").write_text(f"version = 1\nbudget = {budget}\n", encoding="utf-8")
        (root / "CONTEXT.md").write_text("# Root\n\nRoot rule.\n", encoding="utf-8")
        for name, text in files.items():
            path = root / (name.replace("__", "/") + ".md")
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding="utf-8")
        for folder in {p.parent for p in root.rglob("*.md")}:
            if not (folder / "CONTEXT.md").exists():
                (folder / "CONTEXT.md").write_text("# Rules\n\nA rule.\n", encoding="utf-8")
        self.lib = root
        Session(root, backend="lexical").index()

    def test_measure_agrees_with_routing_to_the_token(self):
        words = "word " * 40
        self.library(
            a__plain=f"# Zebra\n\n## Giraffe\n\n{words}\n\n## Walrus\n\n{words}\n",
            a__whole=f"---\ntriggers: [purple elephant]\n---\n# Quokka\n\n## One\n\n{words}\n\n## Two\n\n{words}\n",
            b__scoped=f"---\napplies_to: [projectx]\n---\n# Pangolin\n\n{words}\n")
        session = self.session()
        db, router, _ = session.open_router(view=session.view(scopes=("projectx",)))
        self.addCleanup(db.close)
        sizes = {key: total for key, _, total in capacity.needs(router, session.count)}
        for request, path in (("giraffe", "a/plain.md"), ("walrus", "a/plain.md"),
                              ("purple elephant", "a/whole.md"), ("pangolin", "b/scoped.md")):
            with self.subTest(request):
                (item,) = router.route(request, 5000, session.count)["selection"]
                self.assertTrue(item["id"].startswith(path))
                total = sizes[item["id"]]
                self.assertEqual(router.route(request, total, session.count)["tokens"], total)
                self.assertEqual(router.route(request, total - 1, session.count)["selection"], [])

    def test_a_section_reachable_alone_is_not_declared_lost(self):
        words = "word " * 300
        for field in ("command: /zebra", 'required_for: ["purple zebra"]'):
            with self.subTest(field):
                self.library(a__z=f"---\n{field}\n---\n# Zebra\n\n## Giraffe\n\n{words}\n\n## Walrus\n\n{words}\n")
                self.assertTrue(self.session().route("giraffe")["selection"])
                (only,) = self.findings()
                self.assertIn("asked by their own command or phrase: a/z.md", only["text"])
                shutil.rmtree(self.lib)

    def test_rules_loaded_by_the_phrase_of_a_card_count(self):
        self.library(
            a__CONTEXT="# A\n\n" + "rule " * 150 + "\n",
            a__z="---\ntriggers: [purple elephant]\n---\n# Zebra\n\n" + "word " * 100 + "\n",
            b__CONTEXT='---\nrequired_for: ["purple elephant"]\n---\n# B\n\n' + "rule " * 200 + "\n",
            b__other="# Other\n\nText.\n")
        self.assertEqual(self.session().route("purple elephant")["selection"], [])
        self.assertIn("own command or phrase: a/z.md", " ".join(f["text"] for f in self.findings()))

    def test_cards_behind_a_required_card_that_does_not_fit_are_named(self):
        header = '---\nrequired_for: ["purple zebra"]\n---\n'
        self.library(a__big=header + "# Big\n\n" + "word " * 600 + "\n",
                     a__small=header + "# Small\n\n" + "word " * 50 + "\n",
                     a__other="# Other\n\nText.\n")
        text = " ".join(f["text"] for f in self.findings())
        self.assertIn("own command or phrase: a/small.md", text)
        self.assertIn("never be returned within 500 tokens: a/big.md#0", text)
        self.assertNotIn("other", text)

    def assert_small_not_named(self, header):
        big = '---\nrequired_for: ["purple zebra"]\n---\n# Big\n\n' + "word " * 600 + "\n"
        self.library(a__big=big, a__small=f"---\n{header}\n---\n# Small\n\nText.\n")
        text = " ".join(f["text"] for f in self.findings())
        self.assertIn("a/big.md#0", text)
        self.assertNotIn("a/small.md", text)

    def test_manual_card_its_phrase_never_returns_is_not_named(self):
        self.assert_small_not_named('triggers: [/zed]\nrequired_for: ["purple zebra"]')

    def test_card_never_returned_by_a_phrase_that_loads_heavy_rules_is_not_named(self):
        self.library(b__CONTEXT='---\nrequired_for: ["purple zebra"]\n---\n# Rules\n\n' + "word " * 600 + "\n",
                     b__other="# Other\n\nText.\n",
                     a__small='---\ntriggers: [/zed]\nrequired_for: ["purple zebra"]\n---\n# Small\n\nText.\n')
        text = " ".join(f["text"] for f in self.findings())
        self.assertIn("b/other.md#0", text)
        self.assertNotIn("a/small.md", text)

    def test_card_whose_phrase_is_split_into_sentences_is_not_named(self):
        self.assert_small_not_named('required_for: ["purple zebra. green walrus"]')

    def test_card_whose_phrase_is_split_into_steps_is_not_named(self):
        self.assert_small_not_named('required_for: ["purple zebra then green walrus"]')

    def test_note_absent_for_its_own_scope_is_not_counted(self):
        for size in range(300, 420):
            card = "---\napplies_to: [projectx]\n---\n# Zebra\n\n" + "word " * size + "\n"
            self.library(a__z=card)
            served = self.session().route("zebra", scopes=("projectx",))["selection"]
            plain = self.session().route("zebra")["selection"]
            if served and not plain:
                self.assertEqual([f["state"] for f in self.findings()], ["ok"])
                return
            shutil.rmtree(self.lib)
        self.fail("no size where only the note overflows")

    def test_heavy_root_rules_without_any_card(self):
        self.library()
        (self.lib / "CONTEXT.md").write_text("# Root\n\n" + "rule " * 400 + "\n", encoding="utf-8")
        Session(self.lib, backend="lexical").index()
        self.assertEqual([f["state"] for f in self.findings()], ["warning"])

    def test_route_says_when_cards_are_over_budget(self):
        self.grow("CONTEXT.md", 4000)
        request = "How do I fix a flaky test?"
        proc = self.run_cli("--library", str(self.lib), "route", request)
        self.assertIn("Over budget: ['development/testing/", proc.stdout)


if __name__ == "__main__":
    unittest.main()
