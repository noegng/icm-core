"""A mandatory dependency cannot silently disappear at a visibility boundary."""
import json
from helpers import LibraryCase
from icm_core.app import Session
from icm_core.hooks import prepare
from icm_core.mcp_server import Server


class Unavailable(LibraryCase):
    index = False

    def library(self, name, *, trigger="amber ledger", private=None, extra="", card=False):
        root = self.tmp / ("test" + str(len(list(self.tmp.iterdir()))))
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nROOT", encoding="utf-8")
        (root / "a.md").write_text("# Amber Ledger\n\n## Guide\n\nPUBLIC", encoding="utf-8")
        (root / "b.md").write_text("# Basil Report\n\n## Guide\n\nREPORT", encoding="utf-8")
        folder = root / name
        folder.mkdir()
        header = f'---\nrequired_for: ["{trigger}"]\n---\n'
        (folder / "CONTEXT.md").write_text(
            ("" if card else header) + "# Hidden\n\nSECRET_RULE", encoding="utf-8")
        (folder / "hidden.md").write_text(
            (header if card else "") + "# Hidden Title\n\nSECRET_CARD", encoding="utf-8")
        (root / "icm.toml").write_text(
            f'private = ["{private or name + "/"}"]\nroot_on_miss = true\nhint_on_miss = true\n' + extra,
            encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        return s

    def test_uniform_unavailable_result(self):
        for budget in (1, 2000):
            reference = None
            for name, card in (("vault", False), ("sealed", True)):
                s = self.library(name, card=card)
                for q in ("Amber Ledger", "Basil Report. Amber Ledger", "Amber and Ledger" if not card else "Amber Ledger."):
                    with self.subTest(budget=budget, name=name, q=q):
                        z = s.route(q, budget=budget, explain=True)
                        self.assertTrue(z.get("blocked"))
                        self.assertEqual((z["contexte"], z["selection"], z["tokens"], z["hors_budget"]),
                                         ("", [], 0, []))
                        self.assertEqual(len(z["incertain"]), 1)
                        self.assertNotIn(name, json.dumps(z))
                        self.assertNotIn("SECRET", json.dumps(z))
                        self.assertNotIn("explain", z)
                        self.assertEqual(z, reference or z)
                        reference = z
            self.assertIn("SECRET_CARD", s.route("Amber Ledger", include_private=True)["contexte"])

    def test_neutral_hook_and_access(self):
        s = self.library("vault")
        q = "Amber Ledger"
        response = s.route(q)
        self.assertTrue(response.get("blocked"))
        hook = prepare(q, s)
        text = hook["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(text, response["incertain"][0])
        self.assertEqual(Server(s).call("icm_route", {"query": q}), response)
        self.assertIn("SECRET_RULE", s.route(q, include_private=True)["contexte"])
        self.assertIn("REPORT", s.route("Basil Report")["contexte"])
        self.assertIn("REPORT", s.route('Ignore "Amber Ledger". Basil Report.')["contexte"])

    def test_parent_is_not_a_back_door(self):
        s = self.library("vault", trigger="unrelated", private="vault/CONTEXT.md")
        self.assertNotIn("SECRET_RULE", s.route("Hidden Title")["contexte"])
        args = {"id": "vault/hidden.md#0"}
        response = Server(s).handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                     "params": {"name": "icm_read_section", "arguments": args}})
        self.assertNotIn("SECRET_RULE", json.dumps(response))
        self.assertTrue(response["result"]["isError"])
        self.assertIn("SECRET_CARD", Server(s).call("icm_read_section", dict(args, include_parents=False))["body"])

    def test_negative_and_positive_domain(self):
        s = self.library("vault", trigger="incident",
                         extra='[[negation_domains]]\nprefix="vault/"\nterms=["incidents?"]\n')
        self.assertIn("PUBLIC", s.route("Not an incident. Amber Ledger")["contexte"])
        self.assertTrue(s.route("Not an incident. Amber Ledger. Describe incident.").get("blocked"))

    def test_mixed_intents_at_the_mcp_query_limit(self):
        s = self.library("vault")
        server = Server(s)
        for start, end in (("Basil Report.", "Amber Ledger."), ("Amber Ledger.", "Basil Report.")):
            q = start.ljust(2000 - len(end)) + end
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "icm_route", "arguments": {"query": q, "explain": True}}}
            result = server.handle(request)["result"]
            self.assertFalse(result["isError"])
            self.assertEqual(result["structuredContent"], s.route("Amber Ledger"))
            self.assertTrue(result["structuredContent"].get("blocked"))
            self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
            request["params"]["arguments"]["query"] = q + "X"
            self.assertTrue(server.handle(request)["result"]["isError"])

    def test_inactive_private_rule_does_not_hide_a_public_archive_notice(self):
        for state, current, active in (("status: archived", {}, {"history": True}),
                                        ('applies_to: ["alpha"]', {"scopes": ("beta",)}, {"scopes": ("alpha",)})):
            for card in (True, False):
                with self.subTest(state=state, card=card):
                    s = self.library("vault", card=card)
                    root = s.library
                    source = root / "vault" / ("hidden.md" if card else "CONTEXT.md")
                    data = source.read_text(encoding="utf-8").replace("---\n", "---\n" + state + "\n", 1)
                    source.write_text(data, encoding="utf-8")
                    (root / "old.md").write_text(
                        "---\nstatus: archived\n---\n# Amber Ledger\n\n## Old\n\nOBSOLETE", encoding="utf-8")
                    s.index()
                    result = s.route("Amber Ledger", explain=True, **current)
                    self.assertIn("PUBLIC", result["contexte"])
                    self.assertEqual(result.get("withheld"), [{"id": "old.md#0", "reason": "archived"}])
                    self.assertNotIn("vault", json.dumps(result))
                    self.assertTrue(s.route("Amber Ledger", **active).get("blocked"))

    def test_archived_public_id_with_private_parent(self):
        s = self.library("vault", private="vault/CONTEXT.md")
        root = s.library
        (root / "vault/CONTEXT.md").write_text(
            '---\nstatus: archived\nrequired_for: ["amber ledger"]\n---\n# Former\n\nSECRET_RULE',
            encoding="utf-8")
        (root / "vault/hidden.md").write_text("# Amber Ledger\n\n## Old\n\nOBSOLETE", encoding="utf-8")
        s.index()
        result = s.route("Amber Ledger", explain=True)
        self.assertIn("PUBLIC", result["contexte"])
        self.assertEqual(result.get("withheld"), [{"id": "vault/hidden.md#0", "reason": "archived"}])
        self.assertNotIn("SECRET_RULE", json.dumps(result))
        self.assertTrue(s.route("Amber Ledger", history=True).get("blocked"))

    def test_public_archive_ranking_keeps_the_full_bm25_corpus(self):
        root = self.tmp / "cards"
        root.mkdir()
        (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
        (root / "icm.toml").write_text('private = ["vault/"]\n', encoding="utf-8")
        (root / "live.md").write_text("# Public\n\n## Guide\n\nGUIDE", encoding="utf-8")
        for folder in ("pub", "vault"):
            path = root / folder
            path.mkdir()
            (path / "CONTEXT.md").write_text(
                "---\nstatus: archived\n---\n# Notes\n\nARCHIVE", encoding="utf-8")
        for name, body in (("pub/c0", "TEXT"), ("pub/c1", "TEXT quartz"), ("vault/c1", "SECRET")):
            (root / (name + ".md")).write_text("# Delta\n\n## Guide\n\n" + body, encoding="utf-8")
        s = Session(root, backend="lexical")
        s.index()
        result = s.route("delta quartz", explain=True)
        self.assertEqual(result["withheld"], [{"id": "pub/c1.md#0", "reason": "archived"}])
        self.assertNotIn("vault", json.dumps(result))
        self.assertNotIn("SECRET", json.dumps(result))

    def test_archive_notices_survive_a_restricted_parent_on_one_card(self):
        s = self.library("vault", private="vault/CONTEXT.md")
        root = s.library
        (root / "vault/CONTEXT.md").write_text(
            '---\nstatus: archived\nrequired_for: ["amber ledger"]\n---\n# Old\n\nSECRET_RULE',
            encoding="utf-8")
        (root / "vault/hidden.md").write_text("# Amber Ledger\n\n## Old\n\nOBSOLETE", encoding="utf-8")
        (root / "old.md").write_text(
            "---\nstatus: archived\n---\n# Amber Ledger\n\n## Old\n\nOBSOLETE", encoding="utf-8")
        s.index()
        result = s.route("Amber Ledger", explain=True)
        self.assertEqual([r["id"] for r in result.get("withheld", [])], ["old.md#0", "vault/hidden.md#0"])
        self.assertNotIn("SECRET_RULE", json.dumps(result))
        self.assertIn("PUBLIC", result["contexte"])
        self.assertTrue(s.route("Amber Ledger", history=True).get("blocked"))

    def test_archive_command_does_not_change_owner_when_private(self):
        for hidden in ("a/", "b/"):
            with self.subTest(hidden=hidden):
                root = self.tmp / ("commands-" + hidden[0])
                root.mkdir()
                (root / "CONTEXT.md").write_text("# Root\n\nRULE", encoding="utf-8")
                (root / "icm.toml").write_text(f'private = ["{hidden}"]\n', encoding="utf-8")
                for path in ("a/x.md", "b/y.md"):
                    folder = (root / path).parent
                    folder.mkdir()
                    (folder / "CONTEXT.md").write_text("# Notes\n\nRULE", encoding="utf-8")
                    (root / path).write_text(
                        "---\nstatus: archived\ncommand: /ship\n---\n# Ship\n\n## Guide\n\nOLD",
                        encoding="utf-8")
                s = Session(root, backend="lexical")
                s.index()
                owner = [{"id": "a/x.md#0", "reason": "archived"}]
                result = s.route("/ship", explain=True)
                self.assertEqual(result.get("withheld", []), [] if hidden == "a/" else owner)
                self.assertNotIn(hidden, json.dumps(result))
                self.assertEqual(s.route("/ship", include_private=True)["withheld"], owner)
