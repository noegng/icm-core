"""Lot 3: opt-in menu of candidates (hint_on_miss) and second stage (fallback) on uncertain clauses."""

import json
import sys

from helpers import LibraryCase
from icm_core.app import Session
from icm_core.mcp_server import Server

MISS = "stop when next_cursor is empty"          # body words only: uncertain by default
API = "development/api.md#1"
PRIVATE = "bullet points emojis next_cursor"                          # private card ranks first
NEGATED = "keep the previous stable revision next_cursor not an incident"  # operations/ ranks first
STAGE = r'''
import json, sys, time
data = json.load(sys.stdin)
open(sys.argv[1], "a").write(json.dumps(data) + "\n")
mode = sys.argv[2]
if mode == "sleep":
    time.sleep(5)
choice = {"first": data["candidates"][0]["id"] if data["candidates"] else "NONE",
          "none": "NONE", "bogus": "personal/preferences.md#0", "sleep": "NONE"}.get(mode)
print("garbage" if mode == "garbage" else json.dumps({"choice": choice}))
'''


class Hints(LibraryCase):
    def profile(self, extra):
        path = self.lib / "icm.toml"
        path.write_text(extra + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    def test_off_by_default(self):
        result = Session(self.lib).route(MISS)
        self.assertNotIn("suggestions", result)
        self.assertEqual(result["incertain"], [MISS])

    def test_menu_lists_public_candidates_under_budget(self):
        self.profile("hint_on_miss = true")
        result = Session(self.lib).route(MISS)
        self.assertEqual(result["selection"], [])
        self.assertIn(API, [s["id"] for s in result["suggestions"]])
        self.assertLessEqual(result["tokens"] + result["suggestions_tokens"], result["budget"])
        self.assertLessEqual(len(result["suggestions"]), 3)
        self.assertNotIn(result["suggestions_text"], result["contexte"])  # listed, never loaded
        small = Session(self.lib).route(MISS, budget=5)
        self.assertEqual(small["suggestions"], [])

    def test_menu_skips_private_and_negated_cards(self):
        self.profile("hint_on_miss = true\nhint_count = 5")
        for query, banned in ((PRIVATE, "personal/"), (NEGATED, "operations/")):
            with self.subTest(query=query):
                result = Session(self.lib).route(query)
                self.assertIn(API, [s["id"] for s in result["suggestions"]])
                self.assertFalse([s for s in result["suggestions"] if s["id"].startswith(banned)], result)

    def test_routed_request_gets_no_menu(self):
        self.profile("hint_on_miss = true")
        result = Session(self.lib).route("How should I paginate this list endpoint?")
        self.assertEqual(result["suggestions"], [])

    def test_mcp_returns_the_menu(self):
        self.profile("hint_on_miss = true")
        reply = Server(Session(self.lib)).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "icm_route", "arguments": {"query": MISS}}})
        self.assertIn(API, [s["id"] for s in reply["result"]["structuredContent"]["suggestions"]])


class Fallback(LibraryCase):
    def configure(self, mode, timeout=2):
        self.log = self.tmp / "stage.log"
        script = self.tmp / "stage.py"
        script.write_text(STAGE, encoding="utf-8")
        argv = json.dumps([sys.executable, str(script), str(self.log), mode])
        path = self.lib / "icm.toml"
        self.original = getattr(self, "original", None) or path.read_text(encoding="utf-8")
        path.write_text(self.original +
                        f'\n[fallback]\nkind = "command"\ncommand = {argv}\ntimeout = {timeout}\n', encoding="utf-8")

    def sent(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_choice_is_rebuilt_by_the_engine(self):
        self.configure("first")
        result = Session(self.lib).route(MISS)
        self.assertEqual([(s["id"], s["via"]) for s in result["selection"]], [(API, "fallback")])
        self.assertIn("### development/CONTEXT.md", result["contexte"])
        self.assertEqual(result["incertain"], [])
        self.assertEqual(result["fallback"], [{"clause": MISS, "status": "chosen", "choice": API}])
        self.assertNotIn("body", self.sent()[0]["candidates"][0])  # titles and descriptions only

    def test_stage_never_sees_private_or_negated_cards(self):
        self.configure("first")
        session = Session(self.lib)
        # Both requests reach the stage, and a private or negated card ranks first without the filters.
        session.route(PRIVATE)
        session.route(NEGATED)
        payloads = self.sent()
        self.assertEqual(len(payloads), 2)
        ids = [c["id"] for payload in payloads for c in payload["candidates"]]
        self.assertIn(API, ids)
        self.assertFalse([i for i in ids if i.startswith(("personal/", "operations/"))], ids)

    def test_routed_clauses_never_reach_the_stage(self):
        self.configure("first")
        Session(self.lib).route("How should I paginate this list endpoint?")
        self.assertFalse(self.log.exists())

    def test_none_bogus_garbage_and_timeout_fall_back_silently(self):
        for mode, status in (("none", "none"), ("bogus", "error"), ("garbage", "error"), ("sleep", "error")):
            with self.subTest(mode=mode):
                self.configure(mode, timeout=0.5)
                result = Session(self.lib).route(MISS)
                self.assertEqual(result["selection"], [])
                self.assertEqual(result["incertain"], [MISS])
                self.assertEqual(result["fallback"][0]["status"], status)

    def test_off_by_default(self):
        self.assertNotIn("fallback", Session(self.lib).route(MISS))


class StageEdges(Fallback):
    def test_non_utf8_output_falls_back_silently(self):
        script = self.tmp / "bytes.py"
        script.write_text("import sys\nsys.stdin.read()\nsys.stdout.buffer.write(b'\\xff\\xfe{')\n", encoding="utf-8")
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8") + "\n[fallback]\nkind = \"command\"\ncommand = "
                        + json.dumps([sys.executable, str(script)]) + "\n", encoding="utf-8")
        result = Session(self.lib).route(MISS)
        self.assertEqual(result["fallback"][0]["status"], "error")
        self.assertEqual(result["selection"], [])

    def test_choice_over_budget_is_reported_not_truncated(self):
        self.configure("first")
        result = Session(self.lib).route(MISS, budget=30)
        self.assertEqual(result["selection"], [])
        self.assertEqual(result["hors_budget"], [API])
        self.assertLessEqual(result["tokens"], 30)

    def test_cross_encoder_is_built_only_for_routing(self):
        path = self.lib / "icm.toml"
        path.write_text(path.read_text(encoding="utf-8") + '\n[fallback]\nkind = "cross-encoder"\n'
                        'model_dir = "missing-model"\n', encoding="utf-8")
        server = Server(Session(self.lib))

        def call(name, args):
            return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": args}})["result"]

        self.assertFalse(call("icm_search", {"query": MISS})["isError"])
        self.assertFalse(call("icm_read_section", {"id": API})["isError"])
        self.assertTrue(call("icm_route", {"query": MISS})["isError"])

    def test_menu_never_lists_a_section_already_loaded(self):
        self.configure("none")
        path = self.lib / "icm.toml"
        path.write_text("hint_on_miss = true\nhint_count = 5\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        result = Session(self.lib).route("/postmortem; " + "timeline from evidence without blame owner")
        loaded = {s for item in result["selection"] for s in item["sections"]}
        self.assertTrue(loaded)
        self.assertFalse(loaded & {s["id"] for s in result.get("suggestions", [])})
