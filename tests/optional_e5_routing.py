"""Runs only when the E5 extra and pinned model are usable (see scripts/run_tests.py)."""

import os
import unittest

from helpers import CASES, LibraryCase


class E5Routing(LibraryCase):
    index = False

    def setUp(self):
        from icm_core import backends
        # Resolve the real model before the temporary HOME hides the default cache.
        model, tokens = str(backends.model_dir()), str(backends.tokens_dir())
        super().setUp()
        for name, value in (("ICM_MODEL_DIR", model), ("ICM_TOKENS_DIR", tokens)):
            if value:
                os.environ[name] = value
        from icm_core.app import Session
        self.stats = Session(self.lib, backend="e5").index()

    def test_example_cases_with_e5(self):
        self.assertEqual(self.stats["backend"], "e5")
        session = self.session()
        for query, expected in CASES.items():
            with self.subTest(query=query):
                result = session.route(query)
                self.assertEqual(result["backend"], "e5")
                got = sorted({i["id"].split("#")[0] for i in result["selection"]})
                self.assertEqual(got, sorted(expected))


if __name__ == "__main__":
    unittest.main()
