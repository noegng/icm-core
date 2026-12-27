import unittest

from helpers import CASES, LibraryCase


class Routing(LibraryCase):
    def route(self, query, **kw):
        return self.session().route(query, **kw)

    def paths(self, result):
        return sorted({item["id"].split("#")[0] for item in result["selection"]})

    def test_example_cases_exact(self):
        for query, expected in CASES.items():
            with self.subTest(query=query):
                self.assertEqual(self.paths(self.route(query)), sorted(expected))

    def test_context_carries_parent_rules_once(self):
        result = self.route("How should I paginate this list endpoint?")
        ctx = result["contexte"]
        self.assertTrue(ctx.startswith("### CONTEXT.md"))
        self.assertEqual(ctx.count("### development/CONTEXT.md"), 1)
        self.assertIn("next_cursor", ctx)
        self.assertNotIn("Quarantine", ctx)
        self.assertLessEqual(result["tokens"], result["budget"])

    def test_private_prefix_is_excluded_unless_asked(self):
        hidden = self.route("What tone does Alex prefer in answers?")
        self.assertEqual(hidden["selection"], [])
        self.assertIn("Card reserved for explicit requests.", hidden["incertain"])
        self.assertNotIn("Alex", hidden["contexte"])
        shown = self.route("What tone does Alex prefer in answers?", include_private=True)
        self.assertEqual(self.paths(shown), ["personal/preferences.md"])

    def test_scope_rules_are_mandatory(self):
        result = self.route("we deploy to production after lunch")
        self.assertIn("### operations/CONTEXT.md", result["contexte"])
        flaky = self.route("the test is flaky again")
        self.assertIn("### development/testing/CONTEXT.md", flaky["contexte"])

    def test_negated_domain_is_left_out(self):
        result = self.route("Fix the regression, this is not an incident")
        self.assertEqual(self.paths(result), ["development/testing/regression.md"])
        self.assertNotIn("operations/", result["contexte"])

    def test_commands_and_help(self):
        help_all = self.route("/help")
        self.assertIn("/postmortem — Run an incident and write the postmortem.", help_all["contexte"])
        one = self.route("/help postmortem")
        self.assertIn("Card — operations/incident.md", one["contexte"])
        unknown = self.route("/nope")
        self.assertIn("Unknown mode", unknown["contexte"])
        cmd = self.route("/postmortem")
        self.assertEqual(cmd["selection"][0]["command"], "/postmortem")
        # A command bundles the whole card.
        self.assertEqual(cmd["selection"][0]["sections"], ["operations/incident.md#0", "operations/incident.md#1"])

    def test_budget_is_respected_and_reported(self):
        tight = self.route("Write the changelog then deploy to production", budget=120)
        self.assertLessEqual(tight["tokens"], 120)
        self.assertTrue(tight["hors_budget"] or tight["incertain"])

    def test_continuation_and_empty(self):
        self.assertEqual(self.route("ok")["incertain"], ["Resume the active context"])
        self.assertEqual(self.route("What is the capital of France?")["selection"], [])

    def test_search_ranks_without_filtering(self):
        db, router, backend = self.session().open_router()
        try:
            ranked = router.rank("pagination cursor")
        finally:
            db.close()
        self.assertEqual(backend, "lexical")
        self.assertEqual(ranked[0]["id"], "development/api.md#1")


if __name__ == "__main__":
    unittest.main()
