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
                         {"claude-code": [], "codex": ["hooks.json", "config.toml"], "antigravity": ["hooks.json"],
                          "hermes": []})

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
        self.assertFalse((config.parent / "hooks.json").exists())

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
        self.assertFalse((config.parent / "hooks.json").exists())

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

    def test_codex_non_bmp_paths_round_trip_and_repeat(self):
        import shlex

        lib = self.lib.rename(self.tmp / "l'été 🌿")
        state = self.tmp / "state 🐝"
        args = ("--library", str(lib), "--state", str(state))
        opts = (*args, "integrate", "codex", "--home", str(self.home), "--write")
        self.run_cli(*opts)
        self.assertNotIn("written:", self.run_cli(*opts).stdout)
        folder = self.home / ".codex"
        server = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8"))["mcp_servers"]["icm-core"]
        self.assertEqual(server["args"][-4:], list(args))
        hooks = json.loads((folder / "hooks.json").read_text(encoding="utf-8"))
        group, = hooks["hooks"]["UserPromptSubmit"]
        self.assertEqual(shlex.split(group["hooks"][0]["command"])[-4:], list(args))

    def test_codex_toml_strings_preserve_controls_and_supplementary_characters(self):
        config = self.home / ".codex" / "config.toml"
        server = {"command": "python🌿", "args": ['a"b', "c\\d", "\x7f", "\x00", "\n", "𐐷"]}
        integrate.apply([(config, "toml-mcp", server)], self.home)
        self.assertEqual(tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]["icm-core"], server)

    def test_windows_commands_use_cmd_quoting(self):
        cmd = ["C:\\Program Files\\Python\\python.exe", "-I", "-m", "icm_core", "hook", "codex",
               "--library", "C:\\My Library"]
        windows = integrate.shell_join(cmd, windows=True)
        self.assertEqual(windows, '"C:\\Program Files\\Python\\python.exe" -I -m icm_core hook codex '
                                  '--library "C:\\My Library"')
        self.assertNotIn("'", windows)
        self.assertEqual(integrate.shell_join(["/a b/python", "-I"], windows=False), "'/a b/python' -I")

    @staticmethod
    def _parse_hermes_output(text):
        lines = text.splitlines()
        mcp_cmd = json.loads(next(ln for ln in lines if ln.startswith("    command: ")).split(": ", 1)[1])
        mcp_args = json.loads(next(ln for ln in lines if ln.startswith("    args: ")).split(": ", 1)[1])
        add_line = next(ln for ln in lines if ln.startswith("hermes mcp add "))
        hook_cmd = json.loads(next(ln for ln in lines if ln.startswith("    - command: ")).split(": ", 1)[1])
        hook_timeout = json.loads(next(ln for ln in lines if ln.startswith("      timeout: ")).split(": ", 1)[1])
        return mcp_cmd, mcp_args, add_line, hook_cmd, hook_timeout

    def test_hermes_prints_without_writing_and_respects_home_guard(self):
        out = self.run_cli("--library", str(self.lib), "integrate", "hermes").stdout
        self.assertIn("mcp_servers:\n  icm-core:", out)
        self.assertIn("hermes mcp add icm-core --command ", out)
        self.assertIn("hooks:\n  pre_llm_call:", out)
        self.assertNotIn("UserPromptSubmit", out)
        self.assertEqual(list(self.home.iterdir()), [])

        refused = self.run_cli("--library", str(self.lib), "integrate", "hermes", "--write", check=False)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--home", refused.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

        with_home = self.write("hermes")
        self.assertIn("mcp_servers:\n  icm-core:", with_home)
        self.assertNotIn("written:", with_home)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_hermes_yaml_prints_only_selected_fragment(self):
        import shlex
        import subprocess
        from helpers import clean_env

        state = self.tmp / "it's separate 🐝"
        opts = ("--library", str(self.lib), "--state", str(state))
        self.run_cli(*opts, "index", "--backend", "lexical")
        args = (*opts, "integrate", "hermes")
        preview = self.run_cli(*args).stdout
        mcp = self.run_cli(*args, "--yaml", "mcp").stdout
        hook = self.run_cli(*args, "--yaml", "hook").stdout
        self.assertTrue(mcp.startswith("mcp_servers:\n"))
        self.assertTrue(hook.startswith("hooks:\n"))
        self.assertEqual(len(mcp.splitlines()), 4)
        self.assertEqual(len(hook.splitlines()), 4)
        self.assertIn(mcp, preview)
        self.assertIn(hook, preview)
        self.assertEqual(list(self.home.iterdir()), [])

        _, _, _, cmd, _ = self._parse_hermes_output(preview)
        event = {"hook_event_name": "pre_llm_call", "extra": {"user_message": "Deploy to production tonight"}}
        result = subprocess.run(shlex.split(cmd), env=clean_env(self.home), cwd=self.tmp, timeout=30,
                                input=json.dumps(event), capture_output=True, text=True, check=True)
        self.assertIn("### operations/deploy.md", json.loads(result.stdout)["context"])

    def test_hermes_yaml_escapes_yaml_control_characters_in_paths(self):
        import shlex

        state = self.tmp / "a\x7fb\x85c\x9fd"
        args = ("--library", str(self.lib), "--state", str(state), "integrate", "hermes", "--yaml")
        mcp = self.run_cli(*args, "mcp").stdout
        hook = self.run_cli(*args, "hook").stdout
        self.assertNotRegex(mcp + hook, r"[\x7f-\x9f]")
        argv = json.loads(mcp.split("    args: ", 1)[1])
        command = json.loads(hook.split("    - command: ", 1)[1].splitlines()[0])
        self.assertEqual(argv[-1], str(state.resolve()))
        self.assertEqual(shlex.split(command)[-1], str(state.resolve()))

    def test_hermes_yaml_rejects_ambiguous_requests_before_printing(self):
        opts = ("--library", str(self.lib), "integrate")
        for client, flags in [("codex", []), ("hermes", ["--write", "--home", str(self.home)])]:
            with self.subTest(client=client):
                proc = self.run_cli(*opts, client, "--yaml", "mcp", *flags, check=False)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertIn("--yaml", proc.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_hermes_yaml_rejects_paths_hermes_would_expand(self):
        for part in ("mcp", "hook"):
            with self.subTest(part=part):
                proc = self.run_cli("--library", str(self.lib), "--state", str(self.tmp / "${env:STATE}"),
                                    "integrate", "hermes", "--yaml", part, check=False)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertIn("expand", proc.stderr)
                self.assertNotIn(str(self.tmp), proc.stderr)

    def test_hermes_quotes_spaces_and_quotes_and_passes_state(self):
        import argparse
        import shlex
        import shutil

        lib = self.tmp / "it's lib 🐝"
        shutil.copytree(self.lib, lib)
        state = self.tmp / "state 'dir' 🐝"
        self.run_cli("--library", str(lib), "--state", str(state), "index")
        out = self.run_cli("--library", str(lib), "--state", str(state), "integrate", "hermes").stdout
        self.assertIn("🐝", out)
        self.assertNotIn("\\ud83d", out.lower())
        self.assertNotIn("\\udc1d", out.lower())
        mcp_cmd, mcp_args, add_line, hook_cmd, hook_timeout = self._parse_hermes_output(out)
        self.assertIn("🐝", hook_cmd)

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="cmd")
        mcp = sub.add_parser("mcp")
        mcp_sub = mcp.add_subparsers(dest="action")
        add = mcp_sub.add_parser("add")
        add.add_argument("name")
        add.add_argument("--command")
        add.add_argument("--args", nargs=argparse.REMAINDER)

        tokens = shlex.split(add_line)
        self.assertEqual(tokens[0], "hermes")
        parsed = parser.parse_args(tokens[1:])
        self.assertEqual(parsed.name, "icm-core")
        self.assertEqual(parsed.command, mcp_cmd)
        self.assertEqual(parsed.args, mcp_args)
        self.assertEqual(mcp_args[-4:], ["--library", str(lib.resolve()), "--state", str(state.resolve())])

        hook_tokens = shlex.split(hook_cmd)
        self.assertIn("hook", hook_tokens)
        self.assertIn("hermes", hook_tokens)
        self.assertEqual(hook_tokens[-4:], ["--library", str(lib.resolve()), "--state", str(state.resolve())])
        self.assertIs(type(hook_timeout), int)
        self.assertGreater(hook_timeout, 0)
        self.assertNotIn("--state", integrate.commands(lib)["hook-hermes"])

    def test_hermes_printed_mcp_config_runs_stdio_server(self):
        import shutil
        import subprocess
        from helpers import clean_env

        lib = self.tmp / "it's hermes lib"
        shutil.copytree(self.lib, lib)
        state = self.tmp / "hermes 'state'"
        self.run_cli("--library", str(lib), "--state", str(state), "index")
        out = self.run_cli("--library", str(lib), "--state", str(state), "integrate", "hermes").stdout
        mcp_cmd, mcp_args, *_ = self._parse_hermes_output(out)

        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "icm_route", "arguments": {"query": "Deploy to production tonight"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "icm_search", "arguments": {"query": "pagination cursor", "limit": 2}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "icm_read_section", "arguments": {"id": "development/api.md#1"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "icm_route", "arguments": {"query": "What tone does Alex prefer in answers?"}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "icm_route",
                        "arguments": {"query": "What tone does Alex prefer in answers?", "include_private": True}}},
        ]
        payload = "".join(json.dumps(m) + "\n" for m in messages)
        proc = subprocess.run([mcp_cmd, *mcp_args], input=payload, capture_output=True, text=True,
                              env=clean_env(self.home), timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "icm-core")
        self.assertEqual({t["name"] for t in replies[1]["result"]["tools"]},
                         {"icm_route", "icm_search", "icm_read_section"})
        self.assertEqual(replies[2]["result"]["structuredContent"]["selection"][0]["id"].split("#")[0],
                         "operations/deploy.md")
        self.assertEqual(len(replies[3]["result"]["structuredContent"]["results"]), 2)
        self.assertIn("next_cursor", replies[4]["result"]["structuredContent"]["body"])
        self.assertEqual(replies[5]["result"]["structuredContent"]["selection"], [])
        self.assertEqual(replies[5]["result"]["structuredContent"]["contexte"], "")
        self.assertNotIn("personal/preferences.md", replies[5]["result"]["content"][0]["text"])
        self.assertIn("personal/preferences.md", replies[6]["result"]["content"][0]["text"])

    def test_hermes_status_detects_direct_mcp_server_prudently(self):
        cfg = self.home / ".hermes" / "config.yaml"
        cfg.parent.mkdir(parents=True)

        positives = {
            "block": "mcp_servers:\n  icm-core:\n    command: python3\n    args: [\"-I\"]\n",
            "quoted": "\"mcp_servers\": # servers\n  'icm-core': # mine\n    command: python3\n",
            "four_spaces": "---\nmodel: x\n\nmcp_servers:\n    other:\n        command: foo\n\n    icm-core:\n        command: bar\n",
        }
        for name, content in positives.items():
            with self.subTest(positive=name):
                cfg.write_text(content, encoding="utf-8")
                self.assertEqual(integrate.status(self.home)["hermes"], ["config.yaml"])

        negatives = {
            "commented": "# mcp_servers:\n#   icm-core:\n#     command: python3\n",
            "nested_parent": "profile:\n  mcp_servers:\n    icm-core:\n      command: python3\n",
            "nested_sibling": "mcp_servers:\n  other:\n    icm-core:\n      command: python3\n",
            "top_block_scalar": "notes: |\n  mcp_servers:\n    icm-core:\n      command: python3\n",
            "sibling_block_scalar": "mcp_servers:\n  other:\n    notes: |\n      icm-core:\n        command: python3\n",
            "mcp_block_scalar": "mcp_servers: |\n  icm-core:\n    command: python3\n",
            "prefix_collision": "mcp_servers:\n  icm-core-other:\n    command: python3\n",
            "sequence": "mcp_servers:\n  - name: icm-core\n",
            "string_value": "mcp_servers:\n  other:\n    command: icm-core\n",
            "hook_only": "hooks:\n  pre_llm_call:\n    - command: icm-core hook hermes\n      timeout: 10\n",
            "second_doc": "model: x\n---\nmcp_servers:\n  icm-core:\n    command: python3\n",
            "after_doc_end": "model: x\n...\nmcp_servers:\n  icm-core:\n    command: python3\n",
            "plain_colon_no_space": "mcp_servers:\n  icm-core:value\n",
            "tab_indent": "mcp_servers:\n\ticm-core:\n\t\tcommand: x\n",
            "non_mapping_value": "mcp_servers: \"icm-core\"\n",
            "flow_not_parsed": "mcp_servers: {icm-core: {command: python3}}\n",
        }
        for name, content in negatives.items():
            with self.subTest(negative=name):
                cfg.write_text(content, encoding="utf-8")
                self.assertEqual(integrate.status(self.home)["hermes"], [])


if __name__ == "__main__":
    unittest.main()
