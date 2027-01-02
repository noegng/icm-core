import unittest
from unittest.mock import Mock

import test_compact


class CompactAlignment(unittest.TestCase):
    def setUp(self):
        self.fixture = test_compact.Compact()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_ranked_before_directive(self):
        path = self.fixture.lib / "guide/extra.md"
        path.write_text("---\nrequired_for: [harvest]\n---\n# Orchard\n"
                        "## Orchard\n" + "Fruit " * 2 + "\n## Limits\nKeep these limits. " + "Limit " * 36)
        session = self.fixture.session()
        query = "orchard; harvest; launch"
        full = session.route(query, 5000, include_sources=True)
        self.assertTrue(full["selection"][0].get("required"), full["selection"])
        first, second = full["selection"]
        self.assertEqual(first["id"], "guide/extra.md#0")
        self.assertIn("indices", first)
        self.assertEqual(first["sections"], ["guide/extra.md#0", "guide/extra.md#1"])
        self.assertTrue(second["required"])
        self.assertEqual(second["id"], "guide/card.md#0")
        cost = full["tokens"]
        short = session.route(query, cost - 1, include_sources=True)
        self.assertEqual(short["selection"], full["selection"])
        self.assertTrue(short["compact"])
        for budget, expected in ((cost, dict(full, budget=cost)), (cost - 1, short)):
            for private in (True, False):
                result = session.route(query, budget, include_private=private, include_sources=True)
                self.assertEqual(result, expected)
                self.assertEqual(result["tokens"], len(result["contexte"]))
                self.assertEqual(result["contexte"].count("Keep these limits."), 1)
                self.assertEqual(result["contexte"], "\n\n".join(s["text"] for s in result["sources"]))
        db, router, _ = session.open_router()
        self.addCleanup(db.close)
        for budget in (cost, cost - 1):
            denied = router.route(query, budget, len, exclude=("guide/extra.md#1",))
            self.assertTrue(denied["blocked"])
            self.assertEqual(denied["contexte"], "")

    def test_oversized_scope_stops_before_inference(self):
        session = self.fixture.session()
        db, router, _ = session.open_router()
        self.addCleanup(db.close)
        self.assertIn("compact", router.route("launch", 250, len))
        encoder = Mock(side_effect=AssertionError("unexpected encoding"))
        fallback = Mock()
        for semantic in (True, False):
            router.semantic = semantic
            router.encode = encoder if semantic else None
            router.fallback = None if semantic else fallback
            result = router.route("launch", 250, len)
            self.assertEqual(result["hors_budget"], ["guide/CONTEXT.md"])
            self.assertEqual(result["contexte"], "")
            self.assertEqual(result["tokens"], 0)
            self.assertNotIn("compact", result)
        encoder.assert_not_called()
        self.assertFalse(fallback.mock_calls)
