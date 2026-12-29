"""Integration, validation, lazy-loading, privacy and guardrail tests for the optional logistic router."""

import io
import json
import math
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import CORE, LibraryCase
from icm_core import cli, doctor, learned, lint, receipt, store
from icm_core.app import Session
from icm_core.engine import Router
from icm_core.fallback import build as build_fallback
from icm_core.mcp_server import Server
from icm_core.profile import Profile, ProfileError

MISS = "stop when next_cursor is empty"  # body words only on development/api.md#1
API = "development/api.md#1"
PRIVATE_BLOCK = "preferences tone style next_cursor"  # private card matches label strongly (private_blocked)
NEGATED = "keep the previous stable revision next_cursor not an incident"  # operations/ ranks first


def make_model_dict(
    *,
    weights=None,
    bias=-1.0,
    mean=None,
    std=None,
    prob_threshold=0.80,
    margin_ratio=0.0,
):
    n = len(learned.FEATURE_NAMES)
    if weights is None:
        weights = [0.0] * n
        weights[learned.FEATURE_NAMES.index("body_idf_cov")] = 4.0
        weights[learned.FEATURE_NAMES.index("bm25_pool_norm")] = 2.0
    return {
        "feature_names": list(learned.FEATURE_NAMES),
        "weights": weights,
        "bias": bias,
        "mean": [0.0] * n if mean is None else mean,
        "std": [1.0] * n if std is None else std,
        "prob_threshold": prob_threshold,
        "margin_ratio": margin_ratio,
    }


def write_model(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def append_profile(lib: Path, section: str):
    path = lib / "icm.toml"
    path.write_text(path.read_text(encoding="utf-8") + "\n" + section + "\n", encoding="utf-8")


class LogisticValidationTest(LibraryCase):
    def test_disabled_by_default(self):
        result = Session(self.lib).route(MISS)
        self.assertNotIn("fallback", result)
        self.assertEqual(result["selection"], [])
        self.assertEqual(result["incertain"], [MISS])

    def test_profile_validation_rules(self):
        bad_profiles = [
            {"fallback": {"kind": "logistic"}},
            {"fallback": {"kind": "logistic", "model": "   "}},
            {"fallback": {"kind": "logistic", "model": "m.json\x00"}},
            {"fallback": {"kind": "logistic", "model": "m.json", "mode": "bogus"}},
            {"fallback": {"kind": "command", "command": ["echo"], "mode": "select"}},
            {"fallback": {"kind": "cross-encoder", "model_dir": "x", "mode": "select"}},
            {"fallback": {"kind": "none", "mode": "select"}},
            {"fallback": {"kind": "logistic", "model": "m.json", "min_score": 1.2}},
            {"fallback": {"kind": "logistic", "model": "m.json", "min_score": -0.1}},
            {"fallback": {"kind": "logistic", "model": "m.json", "margin": -0.1}},
        ]
        for data in bad_profiles:
            with self.subTest(data=data), self.assertRaises(ProfileError):
                Profile(data)

    def test_model_json_validation_and_symlinks(self):
        real = write_model(self.tmp / "good.json", make_model_dict())
        loaded = learned.LogisticPairModel.load(real)
        self.assertAlmostEqual(loaded.prob_threshold, 0.80)
        self.assertAlmostEqual(loaded.margin_ratio, 0.0)

        # Missing file
        with self.assertRaises(ValueError):
            learned.LogisticPairModel.load(self.tmp / "absent.json")

        # Symlink refused (final component)
        link = self.tmp / "link.json"
        link.symlink_to(real)
        with self.assertRaises(ValueError):
            learned.LogisticPairModel.load(link)

        # Symlink on parent directory refused (absolute and relative-to-base)
        real_dir = self.tmp / "real_dir"
        real_dir.mkdir()
        real_in_dir = write_model(real_dir / "model.json", make_model_dict())
        link_dir = self.tmp / "link_dir"
        link_dir.symlink_to(real_dir)
        with self.assertRaises(ValueError):
            learned.LogisticPairModel.load(link_dir / "model.json")
        with self.assertRaises(ValueError):
            learned.LogisticPairModel.load("link_dir/model.json", base=self.tmp)
        # Normal file in macOS temp directory (/var/folders/... or /tmp/...) accepted
        ok_in_dir = learned.LogisticPairModel.load(real_in_dir)
        self.assertAlmostEqual(ok_in_dir.prob_threshold, 0.80)
        ok_rel = learned.LogisticPairModel.load("real_dir/model.json", base=self.tmp)
        self.assertAlmostEqual(ok_rel.prob_threshold, 0.80)

        # Directory refused (non-regular file)
        with self.assertRaises(ValueError):
            learned.LogisticPairModel.load(real_dir)

        # Named pipe (FIFO) refused immediately without blocking
        if hasattr(os, "mkfifo"):
            fifo = self.tmp / "pipe.json"
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                learned.LogisticPairModel.load(fifo)

        # Relative parent symlink in icm.toml refused during routing
        lib_dir = self.lib / "real_models"
        lib_dir.mkdir()
        write_model(lib_dir / "model.json", make_model_dict())
        (self.lib / "link_models").symlink_to(lib_dir)
        append_profile(self.lib, '[fallback]\nkind = "logistic"\nmodel = "link_models/model.json"\n')
        with self.assertRaises(ValueError):
            Session(self.lib).fallback()

        # Oversized file refused
        big = self.tmp / "big.json"
        big.write_bytes(b" " * (learned.MAX_BYTES + 1))
        with self.assertRaises(ValueError):
            learned.LogisticPairModel.load(big)

        # Non-object / malformed JSON / NaN / Infinity
        for name, raw in (
            ("array", "[]"),
            ("broken", "{bad"),
            ("nan", json.dumps(make_model_dict()).replace("-1.0", "NaN", 1)),
            ("inf", json.dumps(make_model_dict()).replace("-1.0", "Infinity", 1)),
            ("ninf", json.dumps(make_model_dict()).replace("-1.0", "-Infinity", 1)),
        ):
            p = self.tmp / f"{name}.json"
            p.write_text(raw, encoding="utf-8")
            with self.subTest(case=name), self.assertRaises(ValueError):
                learned.LogisticPairModel.load(p)

        # Schema and value checks
        bad_models = []
        d = make_model_dict()
        d["extra"] = 1
        bad_models.append(("extra_key", d))

        d = make_model_dict()
        del d["margin_ratio"]
        bad_models.append(("missing_key", d))

        d = make_model_dict()
        d["feature_names"][0] = "wrong_feature"
        bad_models.append(("wrong_feature_name", d))

        d = make_model_dict()
        d["feature_names"] = list(reversed(d["feature_names"]))
        bad_models.append(("wrong_feature_order", d))

        d = make_model_dict()
        d["weights"] = d["weights"][:-1]
        bad_models.append(("short_weights", d))

        d = make_model_dict()
        d["mean"] = d["mean"][:-1]
        bad_models.append(("short_mean", d))

        d = make_model_dict()
        d["std"][3] = 0.0
        bad_models.append(("zero_std", d))

        d = make_model_dict()
        d["std"][3] = -1.0
        bad_models.append(("negative_std", d))

        d = make_model_dict()
        d["bias"] = True
        bad_models.append(("bool_bias", d))

        d = make_model_dict()
        d["weights"][0] = False
        bad_models.append(("bool_weight", d))

        d = make_model_dict(prob_threshold=1.01)
        bad_models.append(("threshold_gt_1", d))

        d = make_model_dict(prob_threshold=-0.01)
        bad_models.append(("threshold_lt_0", d))

        d = make_model_dict(margin_ratio=-0.05)
        bad_models.append(("negative_margin", d))

        for label, payload in bad_models:
            p = write_model(self.tmp / f"{label}.json", payload)
            with self.subTest(case=label), self.assertRaises(ValueError):
                learned.LogisticPairModel.load(p)

    def test_threshold_precedence_does_not_get_overwritten_by_defaults(self):
        model_path = write_model(self.lib / "model.json", make_model_dict(prob_threshold=0.80, margin_ratio=0.0))
        append_profile(self.lib, '[fallback]\nkind = "logistic"\nmodel = "model.json"\n')
        session = Session(self.lib)
        stage = session.fallback()
        self.assertAlmostEqual(stage.prob_threshold, 0.80)
        self.assertAlmostEqual(stage.margin_ratio, 0.0)

        # Explicit overrides in icm.toml take precedence.
        prof = Profile({"fallback": {"kind": "logistic", "model": str(model_path), "min_score": 0.65, "margin": 0.12}})
        override_stage = build_fallback(prof.fallback, self.lib, explicit=prof.fallback_explicit)
        self.assertAlmostEqual(override_stage.prob_threshold, 0.65)
        self.assertAlmostEqual(override_stage.margin_ratio, 0.12)

    def test_lazy_loading_for_search_and_read(self):
        append_profile(self.lib, '[fallback]\nkind = "logistic"\nmodel = "missing-model.json"\n')
        server = Server(Session(self.lib))

        def call(name, args):
            return server.handle({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            })["result"]

        self.assertFalse(call("icm_search", {"query": MISS})["isError"])
        self.assertFalse(call("icm_read_section", {"id": API})["isError"])
        self.assertFalse(call("icm_route", {"query": "/help"})["isError"])
        self.assertTrue(call("icm_route", {"query": MISS})["isError"])

        # doctor (including routing lint and MCP /help self-test) and lint must not load the missing model.
        findings = doctor.run(self.lib, routing=True)
        errors = [f for f in findings if f["state"] == doctor.ERROR]
        self.assertEqual(errors, [], findings)
        lint_findings = lint.run(Session(self.lib), doctor.finding, doctor.WARN, doctor.INFO, doctor.OK)
        self.assertTrue(isinstance(lint_findings, list))


class LogisticPrivacyAndGuardrailsTest(LibraryCase):
    def _configure(self, mode="fallback", *, model_data=None, extra_profile=""):
        model_path = self.lib / "logistic_model.json"
        write_model(model_path, model_data or make_model_dict(prob_threshold=0.75, margin_ratio=0.0))
        append_profile(
            self.lib,
            f'{extra_profile}\n[fallback]\nkind = "logistic"\nmodel = "logistic_model.json"\nmode = "{mode}"\n',
        )
        return model_path

    def test_strict_privacy_invariance_stats_features_and_probas(self):
        self._configure("select")
        model = learned.LogisticPairModel.load(self.lib / "logistic_model.json")
        query = "stop when next_cursor is empty zqxvuniqueword"

        s1 = Session(self.lib)
        db1, r1, _ = s1.open_router(with_fallback=True)
        try:
            stats1 = r1._public_stats_for(s1.profile.private)
            pub_ids = sorted(k for k in r1.docs if not k.startswith(s1.profile.private))
            feats1 = stats1.extract_pool(query, pub_ids)
            probs1 = {k: model.predict_proba_row(v) for k, v in feats1.items()}
            res1_sel = s1.route(query)
        finally:
            db1.close()

        # Add a private card full of rare query words AND modify existing private card.
        (self.lib / "personal" / "secret_trap.md").write_text(
            "---\ndescription: \"Secret trap note\"\ntags: [zqxvuniqueword, next_cursor]\n---\n"
            "# Secret\n\n## Trap\n\nzqxvuniqueword next_cursor stop empty " * 5 + "\n",
            encoding="utf-8",
        )
        s2 = Session(self.lib)
        s2.index(write_catalogs=False)
        db2, r2, _ = s2.open_router(with_fallback=True)
        try:
            stats2 = r2._public_stats_for(s2.profile.private)
            self.assertEqual(stats1.idf, stats2.idf)
            self.assertEqual(stats1.avg_body_len, stats2.avg_body_len)
            self.assertEqual(stats1.default_idf, stats2.default_idf)
            self.assertEqual(stats1.max_idf, stats2.max_idf)
            feats2 = stats2.extract_pool(query, pub_ids)
            probs2 = {k: model.predict_proba_row(v) for k, v in feats2.items()}
            self.assertEqual(feats1, feats2)
            self.assertEqual(probs1, probs2)
            # Stats cache is keyed by frozenset(exclude) on Router instance.
            self.assertIs(stats2, r2._public_stats_for(s2.profile.private))
            self.assertIsNot(stats2, r2._public_stats_for(()))
        finally:
            db2.close()

        # Even with private trap card matching query words, no private card is leaked.
        res2_sel = s2.route(query)
        self.assertFalse(any(s.startswith("personal/") for item in res2_sel["selection"] for s in item["sections"]))
        self.assertIn(s2.profile.messages["private_note"], res2_sel["incertain"])
        self.assertEqual(res2_sel["selection"], [])

    def test_private_note_and_zero_leak_in_both_modes(self):
        for mode in ("fallback", "select"):
            with self.subTest(mode=mode):
                lib_copy = self.tmp / f"lib_{mode}"
                import shutil
                shutil.copytree(self.lib, lib_copy, ignore=shutil.ignore_patterns(".icm"))
                write_model(lib_copy / "m.json", make_model_dict(prob_threshold=0.75))
                append_profile(lib_copy, f'\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "{mode}"\n')
                session = Session(lib_copy)
                session.index(write_catalogs=False)
                result = session.route(PRIVATE_BLOCK)
                self.assertEqual(result["selection"], [])
                self.assertIn(session.profile.messages["private_note"], result["incertain"])
                self.assertFalse(any(s.startswith("personal/") for item in result["selection"] for s in item["sections"]))
                # Body-only private query still never leaks any private card.
                body_res = session.route("bullet points emojis next_cursor")
                self.assertFalse(any(s.startswith("personal/") for item in body_res["selection"] for s in item["sections"]))

    def test_fallback_and_select_resolve_miss_with_parents_and_explain(self):
        for mode in ("fallback", "select"):
            with self.subTest(mode=mode):
                lib_copy = self.tmp / f"lib_ok_{mode}"
                import shutil
                shutil.copytree(self.lib, lib_copy, ignore=shutil.ignore_patterns(".icm"))
                write_model(lib_copy / "m.json", make_model_dict(prob_threshold=0.75))
                append_profile(lib_copy, f'\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "{mode}"\n')
                session = Session(lib_copy)
                session.index(write_catalogs=False)
                result = session.route(MISS, explain=True)
                self.assertEqual([(s["id"], s["via"]) for s in result["selection"]], [(API, "fallback")])
                self.assertIn("### development/CONTEXT.md", result["contexte"])
                self.assertEqual(result["incertain"], [])
                self.assertEqual(result["explain"]["clauses"][0]["how"], "fallback")
                clause_cands = result["explain"]["clauses"][0]["candidates"]
                self.assertTrue(any(
                    c["id"] == API and c["verdict"] == "selected"
                    for c in clause_cands
                ))
                if mode == "select":
                    sel_row = next(c for c in clause_cands if c["id"] == API)
                    self.assertAlmostEqual(sel_row["score"], result["selection"][0]["score"], places=4)
                    below_rows = [c for c in clause_cands if c["id"] != API and "score" in c]
                    self.assertTrue(below_rows)
                    for row in below_rows:
                        self.assertEqual(row["verdict"], "below threshold")
                        self.assertLess(row["score"], 0.75)
                # Fallback mode leaves normally routed clauses untouched.
                routed = session.route("How should I paginate this list endpoint?")
                if mode == "fallback":
                    self.assertNotIn("fallback", routed)
                else:
                    self.assertIn("fallback", routed)

    def test_negation_local_and_extended_in_both_modes(self):
        import shutil
        for neg_mode, query in (
            ("local", NEGATED),
            ("extended", "keep the previous stable revision next_cursor, ignore the incident rules"),
        ):
            for mode in ("fallback", "select"):
                with self.subTest(neg=neg_mode, mode=mode):
                    lib_copy = self.tmp / f"lib_neg_{neg_mode}_{mode}"
                    shutil.copytree(self.lib, lib_copy, ignore=shutil.ignore_patterns(".icm"))
                    p = lib_copy / "icm.toml"
                    txt = p.read_text(encoding="utf-8")
                    txt = f'negation = "{neg_mode}"\n' + txt
                    txt += f'\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "{mode}"\n'
                    p.write_text(txt, encoding="utf-8")
                    write_model(lib_copy / "m.json", make_model_dict(prob_threshold=0.75))
                    session = Session(lib_copy)
                    session.index(write_catalogs=False)
                    result = session.route(query)
                    self.assertFalse(
                        any(s.startswith("operations/") for item in result["selection"] for s in item["sections"]),
                        result,
                    )

    def test_lifecycle_superseded_as_of_and_history(self):
        card = self.lib / "development" / "old_api.md"
        card.write_text(
            "---\n"
            "description: \"Old pagination rule\"\n"
            "tags: [pagination]\n"
            "status: superseded\n"
            "superseded_by: development/api.md#1\n"
            "valid_until: 2025-01-01\n"
            "---\n# Old API\n\n## Cursor\n\nUse oldcursor_token pagination marker.\n",
            encoding="utf-8",
        )
        write_model(self.lib / "m.json", make_model_dict(prob_threshold=0.75))
        append_profile(self.lib, '\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "select"\n')
        session = Session(self.lib)
        session.index(write_catalogs=False)

        current = session.route("Use oldcursor_token pagination marker", as_of="2026-01-01")
        self.assertFalse(any(i["id"].startswith("development/old_api.md") for i in current["selection"]))

        past = session.route("Use oldcursor_token pagination marker", as_of="2024-06-01")
        self.assertTrue(any(i["id"].startswith("development/old_api.md") for i in past["selection"]))

        hist = session.route("Use oldcursor_token pagination marker", history=True)
        self.assertTrue(any(i["id"].startswith("development/old_api.md") for i in hist["selection"]))

    def test_required_for_and_scoped_pins_take_priority(self):
        self._configure("select")
        session = Session(self.lib)
        # /postmortem is a command/mode; ensure required/pinned rules still win.
        res = session.route("/postmortem timeline from evidence")
        self.assertTrue(any(i["id"].startswith("operations/incident.md") for i in res["selection"]))

        # Add a scoped_pin rule on active scope operations/ ("production deploy") and verify it stays pinned.
        append_profile(
            self.lib,
            '\n[[scoped_pins]]\nscope = "operations/"\npin = "development/security/review.md#0"\npattern = " api "\n',
        )
        s2 = Session(self.lib)
        s2.index(write_catalogs=False)
        res2 = s2.route("production deploy for api next_cursor")
        self.assertIn("### operations/CONTEXT.md", res2["contexte"])
        self.assertTrue(any(i.get("required") and i["id"] == "development/security/review.md#0"
                            for i in res2["selection"]))

    def test_strict_budget_cli_mcp_and_receipt_replay(self):
        self._configure("select")
        session = Session(self.lib)
        # Tight budget -> reported in hors_budget, never truncated.
        tight = session.route(MISS, budget=30)
        self.assertEqual(tight["selection"], [])
        self.assertEqual(tight["hors_budget"], [API])
        self.assertLessEqual(tight["tokens"], 30)

        # Receipt + replay roundtrip
        rpath = self.tmp / "decision.receipt.json"
        out = io.StringIO()
        code = cli.main(["--library", str(self.lib), "route", "--json", "--receipt", str(rpath), MISS], out=out)
        self.assertEqual(code, 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["selection"][0]["id"], API)

        rout = io.StringIO()
        code = cli.main(["--library", str(self.lib), "replay", str(rpath), MISS], out=rout)
        self.assertEqual(code, 0)
        replay = json.loads(rout.getvalue())
        self.assertTrue(replay["same_decision"])
        self.assertEqual(replay["changed_inputs"], [])

        # MCP icm_route
        server = Server(Session(self.lib))
        reply = server.handle({
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "icm_route", "arguments": {"query": MISS, "explain": True}},
        })["result"]
        self.assertFalse(reply["isError"])
        self.assertEqual(reply["structuredContent"]["selection"][0]["id"], API)
        self.assertEqual(reply["structuredContent"]["explain"]["clauses"][0]["how"], "fallback")

    def test_defense_in_depth_and_runtime_error_resilience(self):
        self._configure("select")
        session = Session(self.lib)
        db, router, _ = session.open_router(with_fallback=True)
        try:
            # Malicious selector returning a private card is filtered out by engine and logged as status="error".
            with mock.patch.object(
                router.fallback,
                "select",
                return_value=([{"id": "personal/preferences.md#0", "score": 0.99}], "chosen"),
            ):
                res = router.route(MISS, 2000, session.count, exclude=session.profile.private)
                self.assertEqual(res["selection"], [])
                self.assertIn(MISS, res["incertain"])
                self.assertEqual(res["fallback"][0]["status"], "error")
                self.assertIsNone(res["fallback"][0]["choice"])

            # Exception inside scoring falls back cleanly to error status.
            with mock.patch.object(router.fallback, "_score_pool", side_effect=RuntimeError("boom")):
                res = router.route(MISS, 2000, session.count, exclude=session.profile.private)
                self.assertEqual(res["selection"], [])
                self.assertEqual(res["fallback"][0]["status"], "error")
        finally:
            db.close()

    def test_deterministic_parity_single_and_window_margin(self):
        # Verify exact probability calculation and margin behavior for choose() vs select().
        model_path = write_model(self.tmp / "det.json", make_model_dict(prob_threshold=0.5, margin_ratio=0.3))
        stage_fb = learned.LogisticStage(model_path, mode="fallback")
        stage_sel = learned.LogisticStage(model_path, mode="select")
        cands = [
            {"id": "a.md#0", "title": "A", "heading": "H", "description": "", "label": "A H", "body": "alpha beta gamma"},
            {"id": "b.md#0", "title": "B", "heading": "H", "description": "", "label": "B H", "body": "alpha beta delta"},
        ]
        stats = learned.PublicCorpusStats({c["id"]: c for c in cands})
        feats = stats.extract_pool("alpha beta", ["a.md#0", "b.md#0"])
        pa = stage_sel.model.predict_proba_row(feats["a.md#0"])
        pb = stage_sel.model.predict_proba_row(feats["b.md#0"])
        self.assertAlmostEqual(pa, pb, places=6)
        self.assertGreater(pa, 0.5)
        # In fallback mode, margin_ratio=0.3 rejects a tie.
        self.assertEqual(stage_fb.choose("alpha beta", cands, corpus_stats=stats), (None, "none"))
        # In select mode, margin_ratio=0.3 keeps both tied candidates above max(threshold, best - margin).
        chosen, status = stage_sel.select("alpha beta", cands, corpus_stats=stats)
        self.assertEqual(status, "chosen")
        self.assertEqual([x["id"] for x in chosen], ["a.md#0", "b.md#0"])


if __name__ == "__main__":
    unittest.main()
