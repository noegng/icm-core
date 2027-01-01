"""Strictness checks for the separate Causes replay."""
import json
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmark/causes"
api = runpy.run_path(str(ROOT / "current.py"))


class CurrentTests(unittest.TestCase):
    def test_types_and_missing(self):
        for left, right in [({}, {"x": "ABSENT"}), ([], ["ABSENT"]), (True, 1),
                            (None, False), ([1, 2], [2, 1])]:
            self.assertTrue(list(api["changes"](left, right)))
        self.assertFalse(list(api["changes"]({"a": 0}, {"a": 0})))

    def test_reference(self):
        ref = json.loads((ROOT / "current-0.3.1.json").read_bytes())
        raw = json.loads((ROOT / "observations.json").read_bytes())["results"]
        with self.assertRaises(ValueError):
            api["check"](ref["expected"]["replay"], raw)

    def test_mutations(self):
        original = {"E": [{"cards": ["one", "two"], "score": 1}]}
        import hashlib
        digest = hashlib.sha256(json.dumps(original, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        api["check"](digest, original)
        for obj in [{}, dict(original, extra=[]), {"E": []},
                    {"E": [{"cards": ["two", "one"], "score": 1}]},
                    {"E": [{"cards": ["one", "two"], "score": 0}]}]:
            with self.assertRaises(ValueError):
                api["check"](digest, obj)
