"""The two faults left in the frozen addendum script: shown there, absent from its companion."""

import copy
import importlib.util
import unittest

from helpers import CORE

SPEC = importlib.util.spec_from_file_location("addendum_sensitivity", CORE / "benchmark" / "addendum" / "sensitivity.py")
companion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(companion)
FROZEN, FIXED = companion.FROZEN, companion.FIXED
LIFE, CAUSES = FROZEN.LIFE, FROZEN.CAUSES
CLAUSE, WHOLE = ("clause", 3, 0.6), ("whole", 3, 0.6)

BOOK = {"shop": {"language": "en", "root": "Ask when unsure.", "folders": {"safety": "Be careful.", "rental": "Be kind."},
                 "private": [], "negations": {"safety/": ["safety"]}}}
CARDS = {key: {"key": key, "book": "shop", "folder": folder, "kind": "current", "front": {}, "title": key.title(), "tags": key,
               "body": body, "path": f"{folder}/{key}.md"}
         for key, folder, body in (("boots", "rental", "Lend boots for a day."), ("helmet", "safety", "Wear a helmet outside."))}


class Sensitivity(unittest.TestCase):
    def shelf(self, *args):
        shelf = LIFE.Shelf(*args, "B", None)
        self.addCleanup(shelf.close)
        return shelf

    @staticmethod
    def served(study, router, query, variant):
        return [s["id"].partition("#")[0] for s in study.bm25(router, query, 2000, variant)["selection"]]

    def test_a_folder_refused_in_one_clause_is_out_of_the_others(self):
        shelf = self.shelf(BOOK, CARDS, "shop")
        task = {"as_of": None, "history": False, "tight": False}
        router = shelf.router("core", "dated", task)
        for query in ("boots and helmet, without safety", "without safety, helmet and boots"):
            with self.subTest(query=query):
                core = shelf.route("core", "dated", {**task, "query": query})["selection"]
                self.assertEqual([s["id"].partition("#")[0] for s in core], ["rental/boots.md"])
                self.assertEqual(self.served(FROZEN, router, query, WHOLE), ["rental/boots.md"])
                self.assertIn("safety/helmet.md", self.served(FROZEN, router, query, CLAUSE))  # the fault, frozen
                self.assertEqual(self.served(FIXED, router, query, CLAUSE), ["rental/boots.md"])
        self.assertEqual(sorted(self.served(FIXED, router, "boots and helmet", CLAUSE)), ["rental/boots.md", "safety/helmet.md"])

    def test_nothing_moves_without_a_refusal_in_another_clause(self):
        books, cards, tasks = FROZEN.material()
        shelf = self.shelf(books, cards, "rink")
        for t in (t for t in tasks if t["book"] == "rink"):
            router = shelf.router("core", "dated", t)
            self.assertEqual(FIXED.bm25_ranking(router, t["query"], "whole"), FROZEN.bm25_ranking(router, t["query"], "whole"))
            if t["family"] != "negation":
                self.assertEqual(FIXED.bm25_ranking(router, t["query"], "clause"), FROZEN.bm25_ranking(router, t["query"], "clause"))

    def test_the_frozen_copy_is_not_corrected_by_accident(self):
        self.assertIsNot(FROZEN, FIXED)
        self.assertIsNot(FROZEN.bm25_ranking, FIXED.bm25_ranking)
        self.assertEqual(FROZEN.read(FROZEN.FROZEN)["files"], FROZEN.hashes())

    def test_a_parenthesis_in_a_description_is_not_an_example(self):
        books, tasks = copy.deepcopy(FROZEN.read(FROZEN.HERE / "handbooks.json")), FROZEN.implicit_material()[1]
        books = {"ferry": books["ferry"]}
        for card in books["ferry"]["cards"].values():
            card["title"] += ' (see deck)'
        cards, arms = books["ferry"]["cards"], {a: CAUSES.IMPLICIT[a] for a in ("LM", "LMI")}
        got = CAUSES.run(books, [t for t in tasks if t["book"] == "ferry"], arms, None)
        by_id, seen = {t["id"]: t for t in tasks}, {"LM": set(), "LMI": set()}
        for arm, rows in got.items():
            for i, row in rows.items():
                if row["menu"]:
                    listed = any("(e.g. " in line for line in row["menu_text"].splitlines())
                    self.assertEqual(companion.frozen_menu_prompt(by_id[i], row), FROZEN.PICK)  # the fault, frozen
                    self.assertEqual(companion.menu_prompt(cards, row), FROZEN.PICK if listed else FROZEN.PICK_PLAIN)
                    seen[arm].add(listed)
        self.assertEqual(seen["LM"], {False})
        self.assertIn(True, seen["LMI"])

    def test_placebo_is_outside_what_bm25_puts_first(self):
        books, cards, tasks = FROZEN.material()
        shelf, given = self.shelf(books, cards, "rink"), 0
        for t in (t for t in tasks if t["book"] == "rink"):
            router = shelf.router("core", "dated", t)
            key = FIXED.retry_card(router, "bm25", "placebo", t["query"], "")
            self.assertNotIn(key, FIXED.search(router, "bm25", t["query"])[:5])
            given += key is not None
        self.assertGreater(given, 50)

    def test_a_translated_anchor_is_caught_by_meaning_alone(self):
        class Vector(tuple):
            def __matmul__(self, other):
                return sum(a * b for a, b in zip(self, other))

        def encoder(text):  # stands for E5: knows that two sentences mean the same
            return Vector((1, 0) if "Tokyo" in text else (0, 1) if "fuse" in text else (0, 0))
        tasks = [{"id": "translated", "query": "quelle heure est-il à Tokyo"}, {"id": "other", "query": "where is the fuse box"}]
        self.assertEqual(FROZEN.leaks(tasks), {})
        self.assertEqual(FROZEN.leaks(tasks, encoder), {"translated": "what time is it in Tokyo"})

    def test_a_changed_conclusion_would_be_reported(self):
        out = FROZEN.read(companion.RESULT)
        companion.unchanged(out)
        for path, value in ((("variants", "chosen", "corrected"), "clause k=3 window=0.6"), (("new_cases", "contexts_changed"), 1),
                            (("retries", "changed"), ["next rink-001"]), (("prompts", "EM", "prompt_changed"), ["ferry-i001"]),
                            (("new_cases", "core_against_corrected_variants", "clause k=3 window=0.6", "p_two_sided"), 0.01)):
            worse = copy.deepcopy(out)
            place = worse
            for key in path[:-1]:
                place = place[key]
            place[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                companion.unchanged(worse)


if __name__ == "__main__":
    unittest.main()
