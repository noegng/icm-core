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


if __name__ == "__main__":
    unittest.main()
