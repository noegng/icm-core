import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from icm_core.app import Session
from icm_core.profile import Profile, ProfileError


class Compact(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "library"
        (self.lib / "guide").mkdir(parents=True)
        self.forms = {}
        for path, meta, title in [
            ("CONTEXT.md", "", "Global"),
            ("guide/CONTEXT.md", "required_for: [launch]", "Domain"),
            ("guide/card.md", "required_for: [launch]\ncommand: /launch\nreview_by: 2020-01-01", "Rocket"),
            ("guide/extra.md", "triggers: [orchard]", "Orchard"),
            ("secret.md", "required_for: [sealed]\ncommand: /hidden", "Hidden"),
        ]:
            body = f"# {title}\n" + ("Long example. " * 24).strip()
            header = f"---\n{meta}\n---\n" if meta else ""
            (self.lib / path).write_text(header + body)
            key = path if path.endswith("CONTEXT.md") else path + "#0"
            brief = "Résumé " + title
            data = json.dumps([key, body, brief], ensure_ascii=False, separators=(",", ":"))
            self.forms[key] = (brief, hashlib.sha256(data.encode()).hexdigest())

    def session(self, enabled=True):
        profile = 'private = ["secret.md"]\n'
        if enabled:
            profile += '[compact]\nlabel = "Short"\nhelp = "See /help NAME."\n'
            for key, (text, stamp) in self.forms.items():
                profile += f'[compact.forms."{key}"]\ntext = "{text}"\ndigest = "{stamp}"\n'
        (self.lib / "icm.toml").write_text(profile)
        session = Session(self.lib, self.root / "state", "lexical")
        session.index(write_catalogs=False)
        session._count = (len, "characters")
        return session

    def test_budget(self):
        long = self.session(False).route("launch", 5000, include_sources=True)
        session = self.session()
        cost = long["tokens"]
        self.assertEqual(session.route("launch", cost, include_sources=True), dict(long, budget=cost))
        short = session.route("launch", cost - 1, include_sources=True)
        self.assertEqual(short["compact"], ["guide/CONTEXT.md", "CONTEXT.md", "guide/card.md#0"])
        self.assertEqual(short["selection"], long["selection"])
        self.assertEqual(short["contexte"], "\n\n".join(s["text"] for s in short["sources"]))
        self.assertIn("review due", short["contexte"])
        self.assertEqual(short["contexte"].count("[Short]"), 1)
        self.assertEqual(session.route("launch", short["tokens"])["contexte"], short["contexte"])
        self.assertNotIn("compact", session.route("launch", short["tokens"] - 1))
        self.assertEqual(session.route("launch", 5000, include_sources=True), long)

    def test_help(self):
        session = self.session()
        for query in ("/help", "/absent"):
            text = session.route(query, 5000)["contexte"]
            short = session.route(query, len(text)-1)
            self.assertEqual(short["compact"], ["/help"])
            self.assertTrue(short["contexte"].endswith("See /help NAME.\n/help /launch /quit"))
            self.assertEqual(session.route(query, short["tokens"]-1)["hors_budget"], ["/help"])
        self.assertNotIn("compact", session.route("/help launch", 10))

    def test_private(self):
        session = self.session()
        self.assertTrue(session.route("sealed", 150)["blocked"])
        self.assertIn("Résumé Hidden", session.route("sealed", 150, include_private=True)["contexte"])

    def test_stale(self):
        key = "guide/card.md#0"
        self.forms[key] = ("edited", self.forms[key][1])
        session = self.session()
        self.assertNotIn("compact", session.route("launch", 250))
        self.assertNotIn("edited", session.route("launch", 650)["contexte"])

    def test_order(self):
        query = "orchard; launch"
        session = self.session()
        result = session.route(query, 5000)
        self.assertEqual([x["id"] for x in result["selection"]], ["guide/extra.md#0", "guide/card.md#0"])
        cost = session.route("launch", 5000)["tokens"]
        fit = session.route(query, cost)
        self.assertEqual([x["id"] for x in fit["selection"]], ["guide/card.md#0"])
        self.assertNotIn("compact", fit)
        small = session.route(query, 600, include_sources=True)
        self.assertEqual(len(small["selection"]), 2)
        self.assertNotIn("guide/extra.md#0", small["compact"])
        self.assertIn("Résumé Global", small["contexte"])

    def test_invalid(self):
        for value in (None, {}, {"label": " "}, {"label": "a\nb"}, {"label": "a", "help": 0},
                      {"label": "a", "extra": 0}, {"label": "a", "forms": {"key": {}}},
                      {"label": "a", "forms": {"key": {"text": " ", "digest": "0"*64}}}):
            with self.subTest(value=value), self.assertRaises(ProfileError):
                Profile({"compact": value})

    def test_source_change_and_command(self):
        session = self.session()
        self.assertIn("Résumé Rocket", session.route("/launch", 250)["contexte"])
        path = self.lib / "guide/card.md"
        path.write_text(path.read_text() + " Changed.")
        session = self.session()
        self.assertNotIn("Résumé Rocket", session.route("/launch", 650)["contexte"])
        self.assertNotIn("compact", session.route("/launch", 250))

    def test_optional_only_overflow(self):
        query = "launch; orchard"
        old = self.session(False)
        cost = old.route("launch", 5000)["tokens"]
        before = old.route(query, cost)
        self.assertEqual(before["hors_budget"], ["guide/extra.md#0"])
        self.assertEqual(self.session().route(query, cost), before)

    def test_multiple_sections_and_shared_parents(self):
        path = self.lib / "guide/check.md"
        parts = ["## First\n" + "Alpha " * 70, "## Second\n" + "Beta " * 70]
        path.write_text("---\nrequired_for: [launch]\n---\n# Check\n" + "\n".join(parts))
        keys = ["guide/check.md#0", "guide/check.md#1"]
        for key, body in zip(keys, parts):
            brief = "Brief " + key[-1]
            data = json.dumps([key, body.strip(), brief], ensure_ascii=False, separators=(",", ":"))
            self.forms[key] = (brief, hashlib.sha256(data.encode()).hexdigest())
        session = self.session()
        result = session.route("launch", 300, include_sources=True)
        self.assertEqual(len(result["selection"]), 2)
        self.assertTrue(all(item["required"] for item in result["selection"]))
        self.assertEqual(result["selection"][1]["sections"], keys)
        ids = [s["id"] for s in result["sources"]]
        self.assertEqual(ids, ["guide/CONTEXT.md", "CONTEXT.md", "guide/card.md#0", *keys])
        self.assertEqual(result["compact"], ids)
        text = result["contexte"]
        self.assertEqual(text.count("### guide/check.md"), 1)
        self.assertEqual(text.count("[Short]"), 1)
        self.assertEqual(text, "\n\n".join(s["text"] for s in result["sources"]))
        self.assertEqual(len(text), result["tokens"])
        self.assertEqual(session.route("launch", len(text))["contexte"], text)
        self.forms[keys[1]] = ("outdated", self.forms[keys[1]][1])
        session = self.session()
        mixed = session.route("launch", 700)
        self.assertEqual(mixed["compact"], ids[:-1])
        self.assertIn(parts[1].strip(), mixed["contexte"])
        self.assertNotIn("outdated", mixed["contexte"])
        failed = session.route("launch", 300)
        self.assertNotIn("compact", failed)
        self.assertTrue(failed["hors_budget"])
        self.assertTrue(failed["incertain"])
        self.assertEqual(failed, self.session(False).route("launch", 300))

    def test_required_after_ranked_match(self):
        path = self.lib / "guide/extra.md"
        path.write_text(path.read_text().replace("triggers:", "required_for: [harvest]\ntriggers:"))
        session = self.session()
        query = "orchard; harvest; launch"
        result = session.route(query, 300)
        self.assertEqual(len(result["selection"]), 2)
        self.assertTrue(all(item.get("required") for item in result["selection"]))

    def test_access_and_single_ranking(self):
        from unittest.mock import patch

        session = self.session()
        for query in ("launch", "/launch", "orchard; launch"):
            public = session.route(query, 600, include_sources=True)
            self.assertEqual(public, session.route(query, 600, include_private=True, include_sources=True))
        db, router, _ = session.open_router()
        self.addCleanup(db.close)
        with patch.object(router, "_similarities", wraps=router._similarities) as score:
            result = router.route("orchard; launch", 600, len)
            self.assertTrue(result["compact"])
            score.assert_called_once()
        for prefix in ("guide/card.md", "guide/CONTEXT.md", "CONTEXT.md"):
            blocked = router.route("launch", 600, len, exclude=(prefix,))
            self.assertTrue(blocked["blocked"])
            self.assertEqual(blocked["contexte"], "")

    def test_blank_help(self):
        Profile({"compact": {"label": "Short", "help": ""}})
        with self.assertRaises(ProfileError):
            Profile({"compact": {"label": "Short", "help": "  "}})
