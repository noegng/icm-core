import io
import json
import unittest

from helpers import LibraryCase

MARKER = "[ICM · pre-routed]"


class Hooks(LibraryCase):
    def hook(self, client, event):
        payload = event if isinstance(event, str) else json.dumps(event)
        proc = self.run_cli("hook", client, "--library", str(self.lib), stdin=payload)
        return proc.stdout.strip()

    def event(self, prompt, cwd=None):
        return {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "cwd": cwd or str(self.tmp),
                "session_id": "fictional"}

    def test_claude_code_and_codex_inject_context(self):
        for client in ("claude-code", "codex"):
            with self.subTest(client=client):
                out = json.loads(self.hook(client, self.event("Deploy to production tonight")))
                spec = out["hookSpecificOutput"]
                self.assertEqual(spec["hookEventName"], "UserPromptSubmit")
                ctx = spec["additionalContext"]
                self.assertTrue(ctx.startswith(MARKER))
                self.assertIn("### operations/deploy.md", ctx)
                self.assertEqual(ctx.count("### operations/CONTEXT.md"), 1)

    def test_silent_cases(self):
        for prompt in ("ok", "thanks!", "/compact", "<command>x</command>", "What is the capital of France?",
                       MARKER + " already routed"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.hook("claude-code", self.event(prompt)), "")
        self.assertEqual(self.hook("claude-code", "not json"), "")
        self.assertEqual(self.hook("claude-code", {"hook_event_name": "Stop"}), "")

    def test_forced_prefix_and_private_exclusion(self):
        forced = json.loads(self.hook("claude-code", self.event("ICM /help")))
        self.assertIn("/postmortem", forced["hookSpecificOutput"]["additionalContext"])
        private = self.hook("claude-code", self.event("ICM What tone does Alex prefer in answers?"))
        self.assertNotIn("Alex", private)

    def test_antigravity(self):
        event = {"hookEventName": "PreInvocation", "invocationNum": 0, "lastUserInput": "Improve the README quickstart",
                 "cwd": str(self.tmp)}
        out = json.loads(self.hook("antigravity", event))
        message = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("### writing/readme.md", message)
        later = json.loads(self.hook("antigravity", {**event, "invocationNum": 1}))
        self.assertEqual(later, {})
        self.assertEqual(json.loads(self.hook("antigravity", "garbage")), {})

    def test_large_input_is_ignored(self):
        self.assertEqual(self.hook("claude-code", " " * 1_100_000), "")

    def test_output_survives_a_non_utf8_pipe(self):
        from icm_core import hooks
        payload = json.dumps(self.event("Deploy to production tonight")).encode()
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        hooks.main("claude-code", str(self.lib), stdin=io.BytesIO(payload), stdout=stdout)
        stdout.flush()
        out = json.loads(stdout.buffer.getvalue().decode("ascii"))
        self.assertTrue(out["hookSpecificOutput"]["additionalContext"].startswith(MARKER))

    def hermes_event(self, user_message, cwd=None, **extra_top):
        event = {"hook_event_name": "pre_llm_call", "cwd": cwd or str(self.tmp),
                 "extra": {"user_message": user_message}}
        event.update(extra_top)
        return event

    def test_hermes_pre_llm_call_injects_context_and_ignores_other_fields(self):
        event = self.hermes_event(
            "Deploy to production tonight",
            conversation_history=[{"role": "user", "content": "What tone does Alex prefer in answers?"}],
            prompt="ignored top-level prompt",
        )
        out = json.loads(self.hook("hermes", event))
        self.assertEqual(set(out), {"context"})
        ctx = out["context"]
        self.assertTrue(ctx.startswith(MARKER))
        self.assertIn("### operations/deploy.md", ctx)
        self.assertEqual(ctx.count("### operations/CONTEXT.md"), 1)
        self.assertNotIn("Alex", ctx)

        # Unrelated user_message ignores matching conversation_history.
        unrelated = self.hermes_event(
            "What is the capital of France?",
            conversation_history=[{"role": "user", "content": "Deploy to production tonight"}],
            prompt="Deploy to production tonight",
        )
        self.assertEqual(self.hook("hermes", unrelated), "")

        # Forced prefix and private exclusion work identically.
        forced = json.loads(self.hook("hermes", self.hermes_event("ICM /help")))
        self.assertIn("/postmortem", forced["context"])
        private = self.hook("hermes", self.hermes_event("ICM What tone does Alex prefer in answers?"))
        self.assertNotIn("Alex", private)

    def test_hermes_silent_and_negative_cases(self):
        events = [
            "not json",
            {"hook_event_name": "UserPromptSubmit", "prompt": "Deploy to production tonight",
             "extra": {"user_message": "Deploy to production tonight"}},
            {"hook_event_name": "PreInvocation", "lastUserInput": "Deploy to production tonight",
             "extra": {"user_message": "Deploy to production tonight"}},
            {"hook_event_name": "pre_llm_call", "prompt": "Deploy to production tonight"},
            {"hook_event_name": "pre_llm_call", "extra": None},
            {"hook_event_name": "pre_llm_call", "extra": []},
            {"hook_event_name": "pre_llm_call", "extra": "Deploy to production tonight"},
            {"hook_event_name": "pre_llm_call", "extra": {"user_message": None}},
            {"hook_event_name": "pre_llm_call", "extra": {"user_message": 42}},
            {"hook_event_name": "pre_llm_call", "extra": {"user_message": True}},
            {"hook_event_name": "pre_llm_call", "extra": {"user_message": ["Deploy to production tonight"]}},
            {"hook_event_name": "pre_llm_call", "extra": {"user_message": {"text": "Deploy to production tonight"}}},
            self.hermes_event(""),
            self.hermes_event("   "),
            self.hermes_event("ok"),
            self.hermes_event("thanks!"),
            self.hermes_event("/compact"),
            self.hermes_event("<command>x</command>"),
            self.hermes_event("What is the capital of France?"),
            self.hermes_event(MARKER + " already routed"),
            " " * 1_100_000,
        ]
        for event in events:
            with self.subTest(event=repr(event)[:80]):
                self.assertEqual(self.hook("hermes", event), "")

        # Broken library stays silent and exits 0.
        proc = self.run_cli("hook", "hermes", "--library", str(self.tmp / "missing"),
                            stdin=json.dumps(self.hermes_event("Deploy to production tonight")))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_hermes_output_survives_a_non_utf8_pipe(self):
        from icm_core import hooks
        payload = json.dumps(self.hermes_event("Deploy to production tonight")).encode()
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        hooks.main("hermes", str(self.lib), stdin=io.BytesIO(payload), stdout=stdout)
        stdout.flush()
        out = json.loads(stdout.buffer.getvalue().decode("ascii"))
        self.assertTrue(out["context"].startswith(MARKER))

    def test_hermes_respects_budget_without_truncating(self):
        profile = self.lib / "icm.toml"
        profile.write_text(profile.read_text(encoding="utf-8").replace("budget = 2000", "budget = 90"),
                           encoding="utf-8")
        self.run_cli("--library", str(self.lib), "index")
        out = json.loads(self.hook("hermes", self.hermes_event("Deploy to production tonight")))
        self.assertIn("Over budget — ", out["context"])
        self.assertIn("operations/deploy.md", out["context"])
        self.assertNotIn("Run the rollback command", out["context"])


class HookLimits(LibraryCase):
    index = False

    def test_middle_omission_never_routes_an_excerpt(self):
        from unittest.mock import patch
        from icm_core import hooks

        session = self.session()
        prompt = "Deploy to production".ljust(1360) + "OMITTED_RULE" + " " * 750 + "END"
        notice = "Request too long for this hook. Use icm-core route --json with the full request before acting."
        submit = {"hook_event_name": "UserPromptSubmit", "prompt": prompt}
        expected = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": notice}}
        hermes = {"hook_event_name": "pre_llm_call", "extra": {"user_message": prompt}}
        anti = {"hookEventName": "PreInvocation", "invocationNum": 0, "lastUserInput": prompt}
        for client, event, output in (
            ("claude-code", submit, expected),
            ("codex", submit, expected),
            ("hermes", hermes, {"context": notice}),
            ("antigravity", anti, {"injectSteps": [{"systemMessage": {"systemMessage": notice}}]}),
        ):
            with self.subTest(client=client), patch.object(
                    session, "route", return_value={"contexte": "", "hors_budget": []}) as route:
                result = hooks.ADAPTERS[client](event, session)
                route.assert_not_called()
                self.assertEqual(result, output)

    def test_limit_counts_code_points_before_folder_hints(self):
        from unittest.mock import patch
        from icm_core import hooks

        session = self.session()
        session.profile.cwd_hints = [{"path": ".", "skip_prefix": "", "unless": None, "append": " HINT"}]
        for ending in ("", "é", "e\u0301"):
            prompt = "🌿" * 1999 + ending
            event = {"hook_event_name": "UserPromptSubmit", "prompt": "  ICM " + prompt + "  ",
                     "cwd": str(self.lib)}
            with self.subTest(length=len(prompt)), patch.object(
                    session, "route", return_value={"contexte": "", "hors_budget": []}) as route:
                result = hooks.user_prompt_submit(event, session)
                if len(prompt) <= 2000:
                    route.assert_called_once_with(prompt + " HINT", withheld=False)
                    self.assertIsNone(result)
                else:
                    route.assert_not_called()
                    self.assertIn("icm-core route --json", result["hookSpecificOutput"]["additionalContext"])

    def test_event_byte_limit_precedes_long_prompt_notice(self):
        from icm_core import hooks

        event = {"hook_event_name": "pre_llm_call", "extra": {"user_message": "🌿" * 2001}}
        raw = json.dumps(event, ensure_ascii=False).encode("utf-8")
        for size in (1_048_575, 1_048_576, 1_048_577):
            with self.subTest(size=size):
                out = io.StringIO()
                hooks.main("hermes", str(self.lib), stdin=io.BytesIO(raw.ljust(size)), stdout=out)
                if size > 1_048_576:
                    self.assertEqual(out.getvalue(), "")
                else:
                    self.assertIn("icm-core route --json", out.getvalue())


if __name__ == "__main__":
    unittest.main()
