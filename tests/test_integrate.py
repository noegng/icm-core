import json
import tomllib
import unittest

from helpers import LibraryCase
from icm_core import integrate


class Integrate(LibraryCase):
    def write(self, client):
        return self.run_cli("--library", str(self.lib), "integrate", client, "--home", str(self.home), "--write").stdout

    def test_writes_only_under_the_given_home_and_is_idempotent(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"theme": "dark", "hooks": {"UserPromptSubmit": [{"hooks": []}]}}))
        self.assertIn("written", self.write("claude-code"))
        data = json.loads(settings.read_text())
        self.assertEqual(data["theme"], "dark")
        groups = data["hooks"]["UserPromptSubmit"]
        self.assertEqual(len(groups), 2)
        self.assertIn("hook claude-code", groups[1]["hooks"][0]["command"])
        self.assertTrue((settings.parent / "settings.json.bak-icm-core").is_file())
        self.assertNotIn("written", self.write("claude-code"))
        self.assertEqual(len(json.loads(settings.read_text())["hooks"]["UserPromptSubmit"]), 2)

    def test_refuses_symlinks_that_leave_home(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "settings.json").write_text("{}")
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "settings.json").symlink_to(outside / "settings.json")
        proc = self.run_cli("--library", str(self.lib), "integrate", "claude-code", "--home", str(self.home),
                            "--write", check=False)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("outside --home", proc.stderr + proc.stdout)
        self.assertEqual((outside / "settings.json").read_text(), "{}")
        self.assertFalse((outside / "settings.json.bak-icm-core").exists())
        (self.home / ".codex").symlink_to(outside, target_is_directory=True)
        proc = self.run_cli("--library", str(self.lib), "integrate", "codex", "--home", str(self.home),
                            "--write", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["settings.json"])

    def test_existing_antigravity_group_is_never_overwritten(self):
        hooks = self.home / ".gemini" / "config" / "hooks.json"
        hooks.parent.mkdir(parents=True)
        hooks.write_text('{"icm-core-preroute": {"PreInvocation": []}}')
        proc = self.run_cli("--library", str(self.lib), "integrate", "antigravity", "--home", str(self.home),
                            "--write", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("already exists", proc.stderr)
        self.assertEqual(hooks.read_text(), '{"icm-core-preroute": {"PreInvocation": []}}')

    def test_wrong_types_in_existing_files_are_reported(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir()
        for content in ('{"hooks": null}', '{"hooks": []}', '{"hooks": {"UserPromptSubmit": {}}}'):
            settings.write_text(content)
            proc = self.run_cli("--library", str(self.lib), "integrate", "claude-code", "--home", str(self.home),
                                "--write", check=False)
            with self.subTest(content=content):
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn("Traceback", proc.stderr)
                self.assertEqual(settings.read_text(), content)
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        config.write_text('mcp_servers = "bad"\n')
        proc = self.run_cli("--library", str(self.lib), "integrate", "codex", "--home", str(self.home),
                            "--write", check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)

    def test_codex_and_antigravity_files_are_valid(self):
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        config.write_text('model = "x"\n')
        self.write("codex")
        self.write("codex")
        parsed = tomllib.loads(config.read_text())
        self.assertEqual(parsed["model"], "x")
        self.assertIn("mcp", parsed["mcp_servers"]["icm-core"]["args"])
        hooks = json.loads((self.home / ".codex" / "hooks.json").read_text())
        self.assertEqual(len(hooks["hooks"]["UserPromptSubmit"]), 1)
        self.write("antigravity")
        agy = json.loads((self.home / ".gemini" / "config" / "hooks.json").read_text())
        self.assertIn("hook antigravity", agy["icm-core-preroute"]["PreInvocation"][0]["command"])
        self.assertEqual(integrate.status(self.home),
                         {"claude-code": [], "codex": ["hooks.json", "config.toml"], "antigravity": ["hooks.json"]})

    def test_generated_hook_command_really_runs(self):
        import shlex
        import subprocess
        from helpers import clean_env

        self.write("claude-code")
        command = json.loads((self.home / ".claude" / "settings.json").read_text())["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        event = {"hook_event_name": "UserPromptSubmit", "prompt": "A token leaked in the logs", "cwd": str(self.tmp)}
        proc = subprocess.run(shlex.split(command), input=json.dumps(event), capture_output=True, text=True,
                              env=clean_env(self.home), timeout=60)
        self.assertIn("### development/security/secrets.md", json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_t3_prints_without_writing(self):
        out = self.write("t3")
        self.assertIn('"icm-core"', out)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_conflicting_codex_entry_is_not_overwritten(self):
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        config.write_text('[mcp_servers.icm-core]\ncommand = "other"\nargs = []\n')
        proc = self.run_cli("--library", str(self.lib), "integrate", "codex", "--home", str(self.home), "--write",
                            check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn('command = "other"', config.read_text())

    def test_inline_mcp_table_is_refused_without_touching_the_file(self):
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir()
        original = 'model = "x"\nmcp_servers = {}\n'
        config.write_text(original)
        proc = self.run_cli("--library", str(self.lib), "integrate", "codex", "--home", str(self.home),
                            "--write", check=False)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("by hand", proc.stderr)
        self.assertEqual(config.read_text(), original)
        tomllib.loads(config.read_text())
        self.assertFalse((config.parent / "config.toml.bak-icm-core").exists())

    def test_state_is_passed_to_hooks_and_mcp(self):
        state = self.tmp / "elsewhere state"
        self.run_cli("--library", str(self.lib), "--state", str(state), "index")
        self.run_cli("--library", str(self.lib), "--state", str(state), "integrate", "codex",
                     "--home", str(self.home), "--write")
        server = tomllib.loads((self.home / ".codex" / "config.toml").read_text())["mcp_servers"]["icm-core"]
        self.assertEqual(server["args"][-2:], ["--state", str(state.resolve())])
        hook = json.loads((self.home / ".codex" / "hooks.json").read_text())
        self.assertIn(str(state.resolve()), hook["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"])
        self.assertNotIn("--state", integrate.commands(self.lib)["mcp"])

    def test_windows_commands_use_cmd_quoting(self):
        cmd = ["C:\\Program Files\\Python\\python.exe", "-I", "-m", "icm_core", "hook", "codex",
               "--library", "C:\\My Library"]
        windows = integrate.shell_join(cmd, windows=True)
        self.assertEqual(windows, '"C:\\Program Files\\Python\\python.exe" -I -m icm_core hook codex '
                                  '--library "C:\\My Library"')
        self.assertNotIn("'", windows)
        self.assertEqual(integrate.shell_join(["/a b/python", "-I"], windows=False), "'/a b/python' -I")


if __name__ == "__main__":
    unittest.main()
