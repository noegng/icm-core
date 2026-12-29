"""Tests for the opt-in Atlas 3 v3 lexical precision filter."""

import ast
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import LibraryCase
from icm_core import atlas3, engine
from icm_core.app import Session
from icm_core.profile import Profile, ProfileError

API_PATH = "development/api.md"
DEPLOY_PATH = "operations/deploy.md"
INCIDENT_PATH = "operations/incident.md"
SECRETS_PATH = "development/security/secrets.md"
PRIVATE_PATH = "personal/preferences.md"
PRIVATE_NOTE = "Card reserved for explicit requests."


def _paths(result):
    return [item["id"].split("#")[0] for item in result["selection"]]


def _unique_paths(result):
    return sorted(set(_paths(result)))


class Atlas3Profile(unittest.TestCase):
    def test_defaults_off_and_accepts_strict_booleans(self):
        self.assertIs(Profile().atlas3, False)
        self.assertIs(Profile({"atlas3": False}).atlas3, False)
        self.assertIs(Profile({"atlas3": True}).atlas3, True)

    def test_rejects_non_boolean_values(self):
        for value in (1, 0, "true", "false", None, [], {}):
            with self.subTest(value=value), self.assertRaises(ProfileError):
                Profile({"atlas3": value})

    def test_module_uses_stdlib_only_and_no_transactional_ablation(self):
        source_path = Path(atlas3.__file__)
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    self.assertNotIn("benchmark", alias.name)
                    self.assertIn(root, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                module = node.module or ""
                root = module.split(".")[0]
                self.assertNotIn("benchmark", module)
                self.assertIn(root, sys.stdlib_module_names | {"__future__"})
        self.assertFalse(hasattr(atlas3, "ABLATION_TRANSACTIONAL"))
        self.assertFalse(hasattr(atlas3, "_TRANSACTIONAL_RE"))
        # Transactional phrasing must stay active (v3 candidate_sober only).
        dec = atlas3.decide("How much does the Deploy rental cost?", [(DEPLOY_PATH, 0.89)], {DEPLOY_PATH: ("Deploy",)})
        self.assertEqual(dec.selected, [DEPLOY_PATH])
        self.assertFalse(dec.abstained)


class Atlas3Integration(LibraryCase):
    def configure_profile(self, extra_toml, *, append=False):
        path = self.lib / "icm.toml"
        current = path.read_text(encoding="utf-8")
        if append:
            path.write_text(current.rstrip() + "\n\n" + extra_toml.strip() + "\n", encoding="utf-8")
        else:
            path.write_text(extra_toml.strip() + "\n" + current, encoding="utf-8")

    def enable_atlas3(self, extra_toml=""):
        text = "atlas3 = true\n" + extra_toml
        self.configure_profile(text)
        return self.session()

    def test_invalid_profile_in_toml_fails_cli(self):
        self.configure_profile('atlas3 = "true"')
        proc = self.run_cli("--library", str(self.lib), "route", "--json", "pagination endpoint", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("atlas3 must be a boolean", proc.stderr)

    def test_off_vs_on_and_cli_session_parity(self):
        query = 'Compte les lettres du titre "HTTP APIs"'
        off_res = self.session().route(query)
        self.assertIn(API_PATH, _unique_paths(off_res))

        session = self.enable_atlas3()
        on_res = session.route(query)
        self.assertEqual(on_res["selection"], [])
        self.assertEqual(on_res["contexte"], "")
        self.assertEqual(on_res["tokens"], 0)

        proc = self.run_cli("--library", str(self.lib), "route", "--json", query)
        cli_res = json.loads(proc.stdout)
        self.assertEqual(cli_res["selection"], [])
        self.assertEqual(cli_res["contexte"], "")

    def test_order_and_scores_preserved(self):
        # First clause matches operations/deploy.md, second matches development/api.md.
        # atlas3.decide sorts selected alphabetically, so Router.route must preserve original order & scores.
        query = "Explain Deploy rollback, and explain HTTP APIs pagination"
        off_res = self.session().route(query)
        session = self.enable_atlas3()
        on_res = session.route(query)
        self.assertEqual(on_res["selection"], off_res["selection"])
        self.assertEqual(on_res["contexte"], off_res["contexte"])
        self.assertTrue(on_res["selection"][0]["id"].startswith(DEPLOY_PATH))
        self.assertTrue(any(item["id"].startswith(API_PATH) for item in on_res["selection"]))

    def test_legitimate_quoted_request_vs_letter_counting(self):
        session = self.enable_atlas3()

        for counting_query in (
            'Compte les lettres du titre "HTTP APIs"',
            'Count the letters in "HTTP APIs"',
        ):
            with self.subTest(query=counting_query):
                res = session.route(counting_query)
                self.assertEqual(res["selection"], [])
                self.assertEqual(res["contexte"], "")

        for quoted_legit in (
            'Explique "Compte les lettres" pour la pagination endpoint',
            'Explain "count the letters" in the HTTP APIs endpoint pagination rule',
        ):
            with self.subTest(query=quoted_legit):
                res = session.route(quoted_legit)
                self.assertIn(API_PATH, _unique_paths(res))
                self.assertIn("next_cursor", res["contexte"])

    def test_scope_negation_correction_inclusive_retention_existential(self):
        session = self.enable_atlas3()

        # Scope exclusion drops every section of a multi-section card (no span-collision leak).
        excluded = session.route("Explain HTTP APIs pagination, not Deploy")
        self.assertIn(API_PATH, _unique_paths(excluded))
        self.assertNotIn(DEPLOY_PATH, _unique_paths(excluded))
        self.assertNotIn("operations/deploy.md", excluded["contexte"])

        # Revision / correction cancels the target and abstains.
        corrected = session.route("Explain HTTP APIs pagination, actually not HTTP APIs")
        self.assertEqual(corrected["selection"], [])
        self.assertEqual(corrected["contexte"], "")

        # Inclusive marker keeps both cards.
        inclusive = session.route("Pas seulement Deploy, mais aussi HTTP APIs")
        self.assertEqual(_unique_paths(inclusive), sorted([API_PATH, DEPLOY_PATH]))

        # Double negation retention protects the mentioned card.
        retained = session.route("Explain Deploy, do not omit HTTP APIs")
        self.assertEqual(_unique_paths(retained), sorted([API_PATH, DEPLOY_PATH]))

        # Existential problem statement does not exclude the card.
        existential = session.route("Il n'y a pas de Deploy disponible, explique la migration")
        self.assertIn(DEPLOY_PATH, _unique_paths(existential))

    def test_runs_before_budget_so_rejected_card_does_not_crowd_out(self):
        session = self.enable_atlas3()
        api_only = session.route("Explain HTTP APIs pagination")
        tight_budget = api_only["tokens"]
        res = session.route("Explain HTTP APIs pagination, not Deploy", budget=tight_budget)
        self.assertIn(API_PATH, _unique_paths(res))
        self.assertNotIn(DEPLOY_PATH, _unique_paths(res))
        self.assertFalse(any(h.startswith(DEPLOY_PATH) for h in res["hors_budget"]))
        self.assertLessEqual(res["tokens"], tight_budget)

    def test_private_only_mixed_policy_and_explicit_private(self):
        # Private-only request containing public terms must drop public false positives.
        off_priv_terms = self.session().route("Show the private file about pagination endpoint")
        self.assertIn(API_PATH, _unique_paths(off_priv_terms))
        session = self.enable_atlas3()
        priv_public_terms = session.route("Show the private file about pagination endpoint")
        self.assertEqual(priv_public_terms["selection"], [])
        self.assertEqual(priv_public_terms["contexte"], "")

        # Private-only request matching a private card preserves private_note.
        priv_only = session.route("Montre le dossier privé sur les preferences de tone")
        self.assertEqual(priv_only["selection"], [])
        self.assertIn(PRIVATE_NOTE, priv_only["incertain"])
        self.assertNotIn("Alex", priv_only["contexte"])

        # Mixed query keeps active public clause and preserves private_note.
        mixed = session.route(
            "Montre le dossier privé sur les preferences de tone et explique la pagination endpoint des HTTP APIs"
        )
        self.assertIn(API_PATH, _unique_paths(mixed))
        self.assertNotIn(PRIVATE_PATH, _unique_paths(mixed))
        self.assertIn(PRIVATE_NOTE, mixed["incertain"])

        # Genuine policy question about protecting private records stays active.
        policy = session.route("Quelle est la politique pour protéger un dossier privé sur les secrets?")
        self.assertIn(SECRETS_PATH, _unique_paths(policy))

        # Explicit --private / include_private=True preserves access to the private card.
        explicit = session.route("Montre le dossier privé sur les preferences de tone", include_private=True)
        self.assertIn(PRIVATE_PATH, _unique_paths(explicit))

        # Ensure private titles are never passed to atlas3.decide, even when exclude=().
        seen_aliases = []
        real_decide = engine.atlas3_decide

        def spy_decide(query, scores, public_aliases=None, **kw):
            seen_aliases.append(dict(public_aliases or {}))
            return real_decide(query, scores, public_aliases=public_aliases, **kw)

        with mock.patch.object(engine, "atlas3_decide", side_effect=spy_decide):
            session.route("Montre le dossier privé sur preferences et explique HTTP APIs", include_private=True)
        self.assertTrue(seen_aliases)
        for aliases in seen_aliases:
            self.assertNotIn(PRIVATE_PATH, aliases)
            self.assertNotIn("Preferences", [name for names in aliases.values() for name in names])

    def test_commands_obligations_and_parent_rules_preserved(self):
        session = self.enable_atlas3()

        cmd = session.route('/postmortem count the letters in "Incidents"')
        self.assertEqual(cmd["selection"][0]["command"], "/postmortem")
        self.assertEqual(_unique_paths(cmd), [INCIDENT_PATH])
        self.assertIn("### operations/CONTEXT.md", cmd["contexte"])

        # Add a card with required_for to verify mandatory obligations survive Atlas 3.
        card = self.lib / "operations" / "mandatory.md"
        card.write_text(
            "---\n"
            'description: "Mandatory audit note."\n'
            "tags: [audit]\n"
            'required_for: ["audit"]\n'
            "---\n"
            "# Mandatory audit\n\n"
            "## Rule\n\n"
            "Keep an audit trail.\n",
            encoding="utf-8",
        )
        Session(self.lib, backend="lexical").index()
        session = Session(self.lib)
        res = session.route('Count the letters in "Mandatory audit"')
        self.assertIn("operations/mandatory.md", _unique_paths(res))
        self.assertIn("### operations/CONTEXT.md", res["contexte"])

    def test_semantic_mode_skips_atlas3(self):
        session = self.enable_atlas3()
        db, router, _ = session.open_router()
        try:
            router.semantic = True
            router._similarities = lambda _text: (None, [0.9] * len(router.docs))
            with mock.patch.object(engine, "atlas3_decide") as spy:
                res = router.route('Count the letters in "HTTP APIs"', 2000, lambda s: len(s.split()))
            spy.assert_not_called()
            self.assertIn(API_PATH, _unique_paths(res))
        finally:
            db.close()

    def test_rejection_triggers_no_fallback_and_no_root_on_miss_or_hint(self):
        self.enable_atlas3("root_on_miss = true\nhint_on_miss = true\nhint_count = 5\n")
        db, router, _ = self.session().open_router()
        try:
            class SpyFallback:
                def __init__(self):
                    self.calls = []

                def choose(self, clause, candidates):
                    self.calls.append((clause, [c["id"] for c in candidates]))
                    return None, "none"

            spy = SpyFallback()
            router.fallback = spy
            res = router.route('Count the letters in "HTTP APIs"', 2000, lambda s: len(s.split()))
            self.assertEqual(res["selection"], [])
            self.assertEqual(res["contexte"], "")
            self.assertEqual(res["suggestions"], [])
            self.assertEqual(spy.calls, [])
        finally:
            db.close()

    def test_hint_on_miss_excludes_other_sections_of_rejected_card(self):
        root = self.tmp / "hint_repro"
        dev = root / "dev"
        dev.mkdir(parents=True)
        (root / "CONTEXT.md").write_text("# Root\n\nRules.\n", encoding="utf-8")
        (root / "icm.toml").write_text(
            "version = 1\natlas3 = true\nhint_on_miss = true\nhint_count = 5\n",
            encoding="utf-8",
        )
        (dev / "CONTEXT.md").write_text("# Dev\n\nKeep changes reversible.\n", encoding="utf-8")
        (dev / "api.md").write_text(
            "---\n"
            'description: "API"\n'
            "tags: [api, pagination]\n"
            "---\n"
            "# HTTP APIs\n\n"
            "## Pagination\n\n"
            "Use cursor.\n",
            encoding="utf-8",
        )
        (dev / "deploy.md").write_text(
            "---\n"
            'description: "Deploy"\n'
            "tags: [deploy]\n"
            "---\n"
            "# Deploy\n\n"
            "## Rollback\n\n"
            "Revert.\n\n"
            "## Canary\n\n"
            "Monitor uniquecanarytoken.\n",
            encoding="utf-8",
        )
        (dev / "observability.md").write_text(
            "---\n"
            'description: "Metrics and alerts."\n'
            "tags: [monitoring]\n"
            "---\n"
            "# Observability\n\n"
            "## Alerts\n\n"
            "Verify uniquelegittoken on dashboards.\n",
            encoding="utf-8",
        )
        Session(root, backend="lexical").index()
        session = Session(root)

        res = session.route(
            "Explain HTTP APIs pagination, not Deploy rollback. Check uniquecanarytoken"
        )
        self.assertEqual(_unique_paths(res), ["dev/api.md"])
        self.assertEqual(res["suggestions"], [])
        self.assertEqual(res["suggestions_text"], "")

        legit = session.route(
            "Explain HTTP APIs pagination, not Deploy rollback. Check uniquecanarytoken and uniquelegittoken"
        )
        self.assertEqual(_unique_paths(legit), ["dev/api.md"])
        self.assertFalse(
            [s for s in legit["suggestions"] if s["id"].startswith("dev/deploy.md")],
            legit["suggestions"],
        )
        self.assertNotIn("dev/deploy.md", legit["suggestions_text"])
        self.assertIn("dev/observability.md#0", [s["id"] for s in legit["suggestions"]])
        self.assertIn("dev/observability.md#0", legit["suggestions_text"])

    def test_mode_rules_not_triggered_when_ordinary_match_is_rejected(self):
        # Card with required_for: ["/postmortem"] must not be pulled in when /postmortem
        # was NOT invoked and the ordinary lexical match on operations/incident.md is rejected.
        supp = self.lib / "operations" / "postmortem-checklist.md"
        supp.write_text(
            "---\n"
            'description: "Checklist for postmortem mode."\n'
            "tags: [checklist]\n"
            'required_for: ["/postmortem"]\n'
            "---\n"
            "# Postmortem checklist\n\n"
            "## Steps\n\n"
            "Verify every timeline entry.\n",
            encoding="utf-8",
        )
        self.enable_atlas3()
        Session(self.lib, backend="lexical").index()
        res = self.session().route('Count the letters in "Incidents"')
        self.assertEqual(res["selection"], [])
        self.assertEqual(res["contexte"], "")

    def test_rejected_siblings(self):
        card = self.lib / "development" / "bundled.md"
        card.write_text("""---
description: "Bundled test card."
tags: [bundled, widget]
intents: ["how should I calibrate the gizmo"]
---
# Bundled widget

## Overview

Widget overview body.

## Alpha

Alpha body with alpha.

## Beta

Beta body.
""", encoding="utf-8")
        session = self.enable_atlas3()
        session.index()
        query = "how should I calibrate the gizmo"
        self.assertIn("Beta body.", session.route(query)["contexte"])
        result = session.route(query + ", not Bundled widget alpha", explain=True)
        self.assertEqual(result["selection"][0]["sections"], ["development/bundled.md#0"])
        self.assertNotIn("Beta body.", result["contexte"])
        self.assertEqual(result["explain"]["clauses"][0]["how"], "intent")

    def test_explain_rejection(self):
        session = self.enable_atlas3()
        result = session.route('Compte les lettres du titre "HTTP APIs"', explain=True)
        self.assertEqual(result["selection"], [])
        clause = result["explain"]["clauses"][0]
        self.assertEqual(clause["how"], "none")
        verdicts = {row["verdict"] for row in clause["candidates"]}
        self.assertIn("rejected by atlas3", verdicts)
        self.assertNotIn("selected", verdicts)

    def test_bundle_does_not_reinject_rejected_section(self):
        # Clause 1 selects card.md#1 via intent (with card intent_scope), clause 2 hits
        # another section of the same card ordinarily and is rejected by Atlas 3.
        # Verify the bundle check keeps rejected ordinary sections out.
        card = self.lib / "development" / "bundled.md"
        card.write_text(
            "---\n"
            'description: "Bundled test card."\n'
            "tags: [bundled, widget]\n"
            'intents: ["how should I calibrate the gizmo"]\n'
            "---\n"
            "# Bundled widget\n\n"
            "## Overview\n\n"
            "Widget overview body.\n\n"
            "## Extra\n\n"
            "Widget extra body.\n",
            encoding="utf-8",
        )
        self.enable_atlas3()
        Session(self.lib, backend="lexical").index()
        db, router, _ = self.session().open_router()
        try:
            real_decide = engine.atlas3_decide

            def drop_bundled(query, scores, public_aliases=None, **kw):
                dec = real_decide(query, scores, public_aliases=public_aliases, **kw)
                return atlas3.Decision(
                    selected=[s for s in dec.selected if s != "development/bundled.md"],
                    abstained=False,
                    removed_scope=dec.removed_scope,
                    suppressed_clauses=dec.suppressed_clauses,
                    active_clauses=dec.active_clauses,
                    dropped_candidates=dec.dropped_candidates,
                    clauses=dec.clauses,
                    warnings=dec.warnings,
                )

            with mock.patch.object(engine, "atlas3_decide", side_effect=drop_bundled):
                res = router.route(
                    "how should I calibrate the gizmo, widget",
                    2000,
                    lambda s: len(s.split()),
                    exclude=router.profile.private,
                )
            # Intent entry development/bundled.md#0 stays, rejected ordinary #1 is NOT bundled in.
            self.assertEqual([item["id"] for item in res["selection"]], ["development/bundled.md#0"])
            self.assertEqual(res["selection"][0]["sections"], ["development/bundled.md#0"])
            self.assertNotIn("Widget extra body.", res["contexte"])
        finally:
            db.close()

    def test_negation_domains_still_work_with_full_query_atlas3(self):
        session = self.enable_atlas3()
        res = session.route("Fix the regression, this is not an incident")
        self.assertEqual(_unique_paths(res), ["development/testing/regression.md"])
        self.assertNotIn("operations/", res["contexte"])


def _write_synthetic_logistic_model(path: Path, *, prob_threshold=0.75, margin_ratio=0.0):
    from icm_core import learned

    n = len(learned.FEATURE_NAMES)
    weights = [0.0] * n
    weights[learned.FEATURE_NAMES.index("body_idf_cov")] = 4.0
    weights[learned.FEATURE_NAMES.index("bm25_pool_norm")] = 2.0
    data = {
        "feature_names": list(learned.FEATURE_NAMES),
        "weights": weights,
        "bias": -1.0,
        "mean": [0.0] * n,
        "std": [1.0] * n,
        "prob_threshold": prob_threshold,
        "margin_ratio": margin_ratio,
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


class Atlas3AndLogisticIntegration(LibraryCase):
    def _configure(self, *, atlas3_enabled=False, fallback_mode=None, extra_top=""):
        path = self.lib / "icm.toml"
        text = path.read_text(encoding="utf-8")
        prefix = ""
        if atlas3_enabled:
            prefix += "atlas3 = true\n"
        if extra_top:
            prefix += extra_top.strip() + "\n"
        text = prefix + text
        if fallback_mode is not None:
            _write_synthetic_logistic_model(self.lib / "m.json")
            text = (
                text.rstrip()
                + f'\n\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "{fallback_mode}"\n'
            )
        path.write_text(text, encoding="utf-8")

    def _copy_lib(self, name, *, atlas3_enabled=False, fallback_mode=None, extra_top=""):
        import shutil

        lib = self.tmp / name
        shutil.copytree(self.lib, lib, ignore=shutil.ignore_patterns(".icm"))
        path = lib / "icm.toml"
        text = path.read_text(encoding="utf-8")
        prefix = ""
        if atlas3_enabled:
            prefix += "atlas3 = true\n"
        if extra_top:
            prefix += extra_top.strip() + "\n"
        text = prefix + text
        if fallback_mode is not None:
            _write_synthetic_logistic_model(lib / "m.json")
            text = (
                text.rstrip()
                + f'\n\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "{fallback_mode}"\n'
            )
        path.write_text(text, encoding="utf-8")
        if fallback_mode != "select" or not atlas3_enabled:
            Session(lib, backend="lexical").index(write_catalogs=False)
        return lib

    def test_four_configurations(self):
        counting_query = 'Compte les lettres du titre "HTTP APIs"'
        miss_query = "stop when next_cursor is empty"

        # 1. Default: both opt-ins off.
        base = self.session()
        res_off_meta = base.route(counting_query)
        self.assertIn(API_PATH, _unique_paths(res_off_meta))
        res_off_miss = base.route(miss_query)
        self.assertEqual(res_off_miss["selection"], [])
        self.assertNotIn("fallback", res_off_miss)

        # 2. atlas3 = true only.
        lib_a3 = self._copy_lib("cfg_atlas3", atlas3_enabled=True)
        res_a3 = Session(lib_a3).route(counting_query)
        self.assertEqual(res_a3["selection"], [])
        self.assertEqual(res_a3["contexte"], "")

        # 3. logistic mode = "select" only.
        lib_sel = self._copy_lib("cfg_select", atlas3_enabled=False, fallback_mode="select")
        res_sel = Session(lib_sel).route(miss_query)
        self.assertEqual([item["id"] for item in res_sel["selection"]], ["development/api.md#1"])
        self.assertEqual(res_sel["selection"][0]["via"], "fallback")
        self.assertIn("fallback", res_sel)

        # 4. Both opt-ins enabled: rejected at Profile validation and CLI.
        lib_both = self._copy_lib("cfg_both", atlas3_enabled=True, fallback_mode="select")
        with self.assertRaises(ProfileError) as ctx:
            Session(lib_both)
        self.assertIn("atlas3", str(ctx.exception))
        self.assertIn("select", str(ctx.exception))
        proc = self.run_cli("--library", str(lib_both), "route", "--json", miss_query, check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("atlas3", proc.stderr)
        self.assertIn("select", proc.stderr)

    def test_combination_rejected_at_runtime(self):
        from icm_core import learned

        model_path = _write_synthetic_logistic_model(self.lib / "m.json")
        stage_sel = learned.LogisticStage(model_path, mode="select")
        session = self.session()
        db, router, _ = session.open_router()
        try:
            # Mutate profile + fallback after construction -> rejected in route().
            router.profile.atlas3 = True
            router.fallback = stage_sel
            with self.assertRaises(ProfileError) as ctx:
                router.route("pagination endpoint", 2000, session.count)
            self.assertIn("atlas3", str(ctx.exception))

            # Construct Router directly with bypassed Profile validation -> rejected in __init__().
            with self.assertRaises(ProfileError):
                engine.Router(db, None, router.profile, fallback=stage_sel)
        finally:
            db.close()

    def test_atlas3_compatible_with_logistic_fallback_mode_and_no_reinject(self):
        root = self.tmp / "compat_fb"
        dev = root / "dev"
        dev.mkdir(parents=True)
        (root / "CONTEXT.md").write_text("# Root\n\nRules.\n", encoding="utf-8")
        (root / "icm.toml").write_text(
            'version = 1\natlas3 = true\n\n[fallback]\nkind = "logistic"\nmodel = "m.json"\nmode = "fallback"\n',
            encoding="utf-8",
        )
        _write_synthetic_logistic_model(root / "m.json", prob_threshold=0.55)
        (dev / "CONTEXT.md").write_text("# Dev\n\nKeep changes reversible.\n", encoding="utf-8")
        (dev / "api.md").write_text(
            "---\ndescription: \"API\"\ntags: [api, pagination]\n---\n# HTTP APIs\n\n## Pagination\n\nUse cursor.\n",
            encoding="utf-8",
        )
        (dev / "deploy.md").write_text(
            "---\ndescription: \"Deploy\"\ntags: [deploy]\n---\n# Deploy\n\n## Rollback\n\nRevert.\n\n"
            "## Canary\n\nMonitor uniquecanarytoken.\n",
            encoding="utf-8",
        )
        (dev / "observability.md").write_text(
            "---\ndescription: \"Metrics and alerts.\"\ntags: [monitoring]\n---\n# Observability\n\n"
            "## Alerts\n\nVerify uniquelegittoken on dashboards.\n",
            encoding="utf-8",
        )
        Session(root, backend="lexical").index()
        db, router, _ = Session(root).open_router(with_fallback=True)
        try:
            seen_pools = []
            real_choose = router.fallback.choose

            def spy_choose(part, pool, **kw):
                seen_pools.append([c["id"] for c in pool])
                return real_choose(part, pool, **kw)

            with mock.patch.object(router.fallback, "choose", side_effect=spy_choose):
                res = router.route(
                    "Explain HTTP APIs pagination, not Deploy rollback. Check uniquecanarytoken and uniquelegittoken",
                    2000,
                    lambda s: len(s.split()),
                    exclude=router.profile.private,
                )
            self.assertIn("dev/api.md", _unique_paths(res))
            self.assertNotIn("dev/deploy.md", _unique_paths(res))
            self.assertTrue(seen_pools)
            flat_seen = [cid for pool in seen_pools for cid in pool]
            self.assertFalse(any(cid.startswith("dev/deploy.md") for cid in flat_seen), flat_seen)
            self.assertTrue(any(cid.startswith("dev/observability.md") for cid in flat_seen), flat_seen)
            self.assertIn("dev/observability.md", _unique_paths(res))
            self.assertEqual(res["fallback"][0]["choice"], "dev/observability.md#0")
        finally:
            db.close()

    def test_atlas3_excludes_rejected_card_from_intent_menu_hints(self):
        root = self.tmp / "hint_intent_repro"
        dev = root / "dev"
        dev.mkdir(parents=True)
        (root / "CONTEXT.md").write_text("# Root\n\nRules.\n", encoding="utf-8")
        (root / "icm.toml").write_text(
            "version = 1\natlas3 = true\nhint_on_miss = true\nhint_count = 5\n\n[intents]\nmenu = true\n",
            encoding="utf-8",
        )
        (dev / "CONTEXT.md").write_text("# Dev\n\nKeep changes reversible.\n", encoding="utf-8")
        (dev / "api.md").write_text(
            "---\ndescription: \"API\"\ntags: [api, pagination]\n---\n# HTTP APIs\n\n## Pagination\n\nUse cursor.\n",
            encoding="utf-8",
        )
        (dev / "deploy.md").write_text(
            "---\ndescription: \"Deploy\"\ntags: [deploy]\n"
            'intents: ["check widget latency drift"]\n---\n# Deploy\n\n## Rollback\n\nRevert.\n',
            encoding="utf-8",
        )
        (dev / "observability.md").write_text(
            "---\ndescription: \"Metrics and alerts.\"\ntags: [monitoring]\n"
            'intents: ["check widget error spike"]\n---\n# Observability\n\n## Alerts\n\nInspect alerts.\n',
            encoding="utf-8",
        )
        Session(root, backend="lexical").index()
        res = Session(root).route("Explain HTTP APIs pagination, not Deploy rollback. check widget")
        self.assertEqual(_unique_paths(res), ["dev/api.md"])
        sugg_ids = [s["id"] for s in res["suggestions"]]
        self.assertFalse(any(sid.startswith("dev/deploy.md") for sid in sugg_ids), sugg_ids)
        self.assertNotIn("dev/deploy.md", res["suggestions_text"])
        self.assertIn("dev/observability.md#0", sugg_ids)

    def test_atlas3_preserves_lifecycle_budget_negation_and_privacy(self):
        old_card = self.lib / "development" / "legacy_api.md"
        old_card.write_text(
            "---\n"
            'description: "Legacy pagination"\n'
            "tags: [legacytoken]\n"
            "status: superseded\n"
            "superseded_by: development/api.md#1\n"
            "valid_until: 2025-01-01\n"
            "---\n# Legacy API\n\n## Old\n\nUse legacytoken.\n",
            encoding="utf-8",
        )
        self._configure(
            atlas3_enabled=True,
            fallback_mode="fallback",
            extra_top='negation = "extended"',
        )
        session = self.session()
        session.index(write_catalogs=False)

        # Lifecycle honored.
        current = session.route("legacytoken", as_of="2026-01-01")
        self.assertFalse(any(i["id"].startswith("development/legacy_api.md") for i in current["selection"]))
        past = session.route("legacytoken", as_of="2024-06-01")
        self.assertTrue(any(i["id"].startswith("development/legacy_api.md") for i in past["selection"]))
        hist = session.route("legacytoken", history=True)
        self.assertTrue(any(i["id"].startswith("development/legacy_api.md") for i in hist["selection"]))

        # Budget alert on mandatory scope / required card preserved.
        over_scope = session.route("production deploy rollback", budget=5)
        self.assertEqual(over_scope["selection"], [])
        self.assertIn(session.profile.messages["scope_over_budget"], over_scope["incertain"])
        self.assertTrue(over_scope["hors_budget"])

        over_req = session.route("/postmortem timeline", budget=5)
        self.assertEqual(over_req["selection"], [])
        self.assertIn(session.profile.messages["required_over_budget"], over_req["incertain"])
        self.assertTrue(over_req["hors_budget"])

        # Extended negation + privacy preserved.
        neg = session.route("Explain HTTP APIs pagination, ignore the incident rules")
        self.assertIn(API_PATH, _unique_paths(neg))
        self.assertFalse(any(p.startswith("operations/") for p in _unique_paths(neg)))

        priv = session.route("preferences tone style next_cursor")
        self.assertEqual(priv["selection"], [])
        self.assertIn(PRIVATE_NOTE, priv["incertain"])


if __name__ == "__main__":
    unittest.main()
