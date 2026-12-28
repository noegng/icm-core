"""Lot 2: offline metadata compiler (icm-core enrich), compiled merge, freshness, distill."""

import json
import sys

from helpers import LibraryCase
from icm_core import enrich
from icm_core.app import Session

ART = "icm.compiled.json"
MOCK = r'''
import json, sys
data = json.load(sys.stdin)
sec = data["section"]
assert "personal/" not in sec["path"], "private section sent"
open(sys.argv[1], "a").write(sec["path"] + "\n")
if "{bad}" in sys.argv[2:] and sec["path"].endswith("readme.md"):
    print("not json")
else:
    print(json.dumps({"tags": ["mock" + str(len(sec["body"]) % 7)],
                      "intents": ["mock phrasing about " + sec["heading"].lower()],
                      "eval_cases": [{"query": sec["title"], "expect": [sec["path"]]}]}))
'''


class Enrich(LibraryCase):
    def art(self):
        return json.loads((self.lib / ART).read_text(encoding="utf-8"))

    def test_heuristic_is_deterministic_and_skips_private(self):
        self.run_cli("--library", str(self.lib), "enrich")
        first = (self.lib / ART).read_bytes()
        self.run_cli("--library", str(self.lib), "enrich", "--rebuild")
        self.assertEqual(first, (self.lib / ART).read_bytes())
        data = self.art()
        self.assertEqual(data["generator"], "heuristic-1")
        self.assertFalse([k for k in data["sections"] if k.startswith("personal/")])
        for entry in data["sections"].values():
            enrich.check_entry("x", entry)

    def test_hand_written_metadata_win(self):
        api = "development/api.md#1"
        sections = {api: {"source_digest": self.digest(api), "tags": ["zebra"], "intents": ["zebra crossing"]}}
        enrich.dump(self.lib / ART, sections, "test")
        session = Session(self.lib)
        session.index()
        db, router, _ = session.open_router()
        db.close()
        self.assertNotIn("zebra", router.docs[api]["label"])       # hand tags exist on this card
        self.assertEqual(router.docs[api]["intents"], ["zebra crossing"])  # no hand intents: compiled used

    def test_compiled_tags_fill_a_card_without_tags(self):
        card = self.lib / "writing/notes.md"
        card.write_text("---\ndescription: \"Meeting notes.\"\n---\n# Notes\n\n## Format\n\nOne line per decision.\n",
                        encoding="utf-8")
        key = "writing/notes.md#0"
        Session(self.lib).index()
        enrich.dump(self.lib / ART, {key: {"source_digest": self.digest(key), "tags": ["minutes"]}}, "test")
        session = Session(self.lib)
        session.index()
        self.assertEqual([s["id"] for s in session.route("minutes")["selection"]], [key])

    def test_stale_entries_are_ignored_and_reported(self):
        self.run_cli("--library", str(self.lib), "enrich")
        flaky = self.lib / "development/testing/flaky.md"
        flaky.write_text(flaky.read_text(encoding="utf-8") + "\nAlso tag the owner.\n", encoding="utf-8")
        st = enrich.status(self.lib, ART, private=("personal/",))
        self.assertEqual(st["stale"], ["development/testing/flaky.md#0"])
        out = self.run_cli("--library", str(self.lib), "check").stdout
        self.assertIn("1 stale", out)
        session = Session(self.lib)
        session.index()
        db, router, _ = session.open_router()
        db.close()
        self.assertNotIn("intents", router.docs["development/testing/flaky.md#0"])
        report = json.loads(self.run_cli("--library", str(self.lib), "enrich").stdout.splitlines()[0])
        self.assertEqual(report["recomputed"], 1)

    def test_distilled_intents_survive_rebuild(self):
        self.run_cli("--library", str(self.lib), "distill", "development/api.md#1", "the", "list", "never", "ends")
        self.run_cli("--library", str(self.lib), "enrich", "--rebuild")
        entry = self.art()["sections"]["development/api.md#1"]
        self.assertEqual(entry["distilled"], ["the list never ends"])
        self.assertEqual(enrich.load(self.lib / ART)["development/api.md#1"]["intents"][0], "the list never ends")
        failed = self.run_cli("--library", str(self.lib), "distill", "personal/preferences.md#0", "x y",
                              check=False)
        self.assertEqual(failed.returncode, 2)

    def test_command_provider_with_a_mock(self):
        log = self.tmp / "sent.log"
        script = self.tmp / "mock.py"
        script.write_text(MOCK, encoding="utf-8")
        self.run_cli("--library", str(self.lib), "enrich", "--provider", "command", "--command",
                     sys.executable, str(script), str(log))
        data = self.art()
        self.assertTrue(data["generator"].startswith("command:"))
        self.assertTrue(all(e["intents"][0].startswith("mock phrasing") for e in data["sections"].values()))
        self.assertNotIn("personal/", log.read_text(encoding="utf-8"))

    def test_bad_provider_output_keeps_previous_entry(self):
        self.run_cli("--library", str(self.lib), "enrich")
        before = self.art()["sections"]["writing/readme.md#0"]
        script = self.tmp / "mock.py"
        script.write_text(MOCK, encoding="utf-8")
        proc = self.run_cli("--library", str(self.lib), "enrich", "--rebuild", "--provider", "command",
                            "--command", sys.executable, str(script), str(self.tmp / "log"), "{bad}", check=False)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.art()["sections"]["writing/readme.md#0"], before)

    def test_malformed_artifact_is_refused(self):
        (self.lib / ART).write_text('{"version": 1, "sections": {"x": {"tags": "no"}}}', encoding="utf-8")
        proc = self.run_cli("--library", str(self.lib), "index", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("tags", proc.stderr)

    def digest(self, key):
        db, router, _ = Session(self.lib).open_router()
        db.close()
        d = router.docs[key]
        return enrich.content_digest(d["path"], d["title"], d["heading"], d["description"], d["body"])
