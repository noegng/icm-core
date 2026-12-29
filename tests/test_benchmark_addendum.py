"""Faults found in the first lifecycle and causes studies must not come back in the addendum."""

import importlib.util
import inspect
import json
import re
import unittest
from contextlib import closing
from pathlib import Path

from helpers import CORE

HERE = CORE / "benchmark" / "addendum"


def load():
    spec = importlib.util.spec_from_file_location("addendum_study", HERE / "study.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


study = load()
LIFE, CAUSES = study.LIFE, study.CAUSES


class Addendum(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books, cls.cards, cls.tasks = study.material()
        cls.shelf = LIFE.Shelf(cls.books, cls.cards, "rink", "B", None)
        cls.addClassCleanup(cls.shelf.close)
        cls.mine = [t for t in cls.tasks if t["book"] == "rink"]

    def test_new_requests_hold_no_built_in_anchor_and_old_ones_did(self):
        self.assertEqual(study.leaks(study.implicit_material()[1]), {})
        old = study.leaks(CAUSES.material("test")[1])
        self.assertEqual(sorted(old), ["bees-i031", "cinema-i084"])
        self.assertGreaterEqual(study.near_copy("who won the match last night", "who won the football match last night"), study.NEAR_WORDS)

    def test_every_ranker_can_read_a_new_card_when_it_retries(self):
        tried = 0
        for t in self.mine:
            for ranker in ("core", "bm25"):
                router, first = self.shelf.router("core", "dated", t), study.route(self.shelf, ranker, "dated", t)["contexte"]
                ranked = study.search(router, ranker, t["query"])
                key = study.retry_card(router, ranker, "next", t["query"], first)
                unseen = [k for k in ranked if router.docs[k]["body"] not in first]
                self.assertEqual(key, unseen[0] if unseen else None)
                tried += bool(key) and ranker == "bm25"
        self.assertGreater(tried, 20)
        # The first study's BM25 client looked again at the only card it had been given.
        t = self.mine[0]
        router = self.shelf.router("core", "dated", t)
        first = LIFE.bm25(router, t["query"], 2000)["contexte"]
        self.assertIsNone(LIFE.second_context(self.shelf, "dated", "bm25", t, first))
        self.assertIsNotNone(study.retry_card(router, "bm25", "next", t["query"], first))

    def test_a_retry_never_reads_a_private_or_refused_card(self):
        for t in self.mine:
            router = self.shelf.router("core", "dated", t)
            for ranker in ("core", "bm25"):
                for policy in ("next", "placebo"):
                    key = study.retry_card(router, ranker, policy, t["query"], "") or ""
                    self.assertFalse(key.startswith("payroll/"), t["query"])
                    self.assertFalse(t["barred"] and key.startswith(t["barred"]), t["query"])

    def test_placebo_is_outside_what_the_ranker_puts_first(self):
        for t in self.mine:
            router = self.shelf.router("core", "dated", t)
            self.assertNotIn(study.retry_card(router, "core", "placebo", t["query"], ""), study.search(router, "core", t["query"])[:5])

    def test_what_decides_a_retry_or_a_pick_never_receives_the_expected_answer(self):
        for function in (study.search, study.retry_card, study.lookups, study.add, study.final_cards):
            source = inspect.getsource(function)
            self.assertIsNone(re.search(r"\btasks?\b|gold|family|\bcards\[", source.replace('row["cards"]', "")), function.__name__)
        body = inspect.getsource(study.run_agent) + inspect.getsource(study.menu_request) + inspect.getsource(study.apply_request)
        self.assertNotRegex(body, r"gold|family|grade|\bok\b")

    def test_only_real_lookups_are_counted(self):
        self.assertEqual(study.lookups("Every 90 minutes.", None), 1)
        self.assertEqual(study.lookups("NOT FOUND", None), 2)  # it searched, there was nothing new to read
        self.assertEqual(study.lookups("not found.", "ice/brine.md#1"), 3)

    def test_library_a_is_scored_on_what_it_can_answer(self):
        arms = study.again(None)["library_a"]
        self.assertEqual({(a["answerable"], a["not_answerable"]) for a in arms.values()}, {(66, 42)})

    def test_an_extra_card_is_not_a_clean_answer(self):
        for arm in study.again(None)["negation"].values():
            self.assertEqual(arm["right_and_nothing_else"] + len(arm["extra"]), arm["reported"])
            self.assertEqual(len(arm["extra"]), 3)
        task = {"gold": "a.md"}
        self.assertEqual([study.utility(task, c, 2) for c in (["a.md"], [], ["a.md", "b.md"], ["b.md"])], [1, 0, -2, -2])
        self.assertEqual(study.utility({"gold": None}, ["b.md"], 2), -2)

    def test_sign_test_counts_both_tails(self):
        self.assertEqual(study.two_sided(5, 0), 0.0625)  # one-sided, this read 0.03
        self.assertEqual(study.two_sided(5, 0), study.two_sided(0, 5))
        self.assertEqual((study.two_sided(0, 0), study.two_sided(3, 3)), (1.0, 1.0))

    def test_engine_drift_is_named_apart_from_the_replay(self):
        self.assertEqual(study.drift({"a.py": "1", "b.py": "2"}, {"a.py": "1", "b.py": "3", "c.py": "4"}), ["b.py", "c.py"])
        self.assertIn("lifecycle", study.drifts())

    def test_the_menu_prompt_speaks_of_examples_only_when_there_are_some(self):
        self.assertIn("example in parentheses", study.PICK)
        self.assertNotIn("parentheses", study.PICK_PLAIN)

    def test_frozen_inputs_are_unchanged(self):
        self.assertEqual(json.loads((HERE / "FROZEN.json").read_text(encoding="utf-8"))["files"], study.hashes())


if __name__ == "__main__":
    unittest.main()
