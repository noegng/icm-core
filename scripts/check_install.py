#!/usr/bin/env python3
"""Exercise the installed wheel and console script from a blank, temporary home."""

import json
import os
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def main():
    import icm_core
    from icm_core import ui

    prefix = Path(sys.prefix).resolve()
    check(sys.prefix != sys.base_prefix, "Use a fresh virtual environment")
    check(Path(icm_core.__file__).resolve().is_relative_to(prefix), "Expected an installed, non-editable wheel")
    for asset, _ in ui.ASSETS.values():
        check((ui.WEB / asset).is_file(), f"Missing playground asset in the installed wheel: {asset}")
    cli = Path(sysconfig.get_path("scripts")) / ("icm-core.exe" if os.name == "nt" else "icm-core")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        home, cwd = base / "home", base / "empty space"
        home.mkdir()
        cwd.mkdir()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / "config"),
                   XDG_CACHE_HOME=str(home / "cache"), PYTHONUTF8="1", PYTHONNOUSERSITE="1",
                   PYTHONDONTWRITEBYTECODE="1", TMPDIR=tmp, TEMP=tmp, TMP=tmp)
        lib, state = base / "livres #1 bientôt %", base / "état #2 %"

        def run(*args, stdin="", code=0):
            proc = subprocess.run([cli, *args], input=stdin, encoding="utf-8", cwd=cwd,
                                  env=env, capture_output=True, timeout=30)
            check(proc.returncode == code, f"Unexpected exit {proc.returncode} for {args[0]}: {proc.stderr}")
            return proc.stdout

        run("route", "nothing", code=2)
        run("init", lib, "--example")
        opts = ("--library", lib, "--state", state)
        run(*opts, "index", "--backend", "lexical")
        check(not (lib / ".icm").exists(), "State was written in the library")
        query = "How should I paginate this list endpoint?"
        ctx = json.loads(run(*opts, "route", query, "--json"))["contexte"]
        check("next_cursor" in ctx and ctx.count("### CONTEXT.md") == 1, "Missing API rule or repeated parent")
        event = {"hook_event_name": "UserPromptSubmit", "prompt": query}
        for name in ("codex", "claude-code"):
            response = json.loads(run(*opts, "hook", name, stdin=json.dumps(event)))
            check(ctx in response["hookSpecificOutput"]["additionalContext"], f"Missing context in {name}")
        private = "What tone does Alex prefer in answers?"
        event["prompt"] = private
        check(not run(*opts, "hook", "codex", stdin=json.dumps(event)), "Unexpected private hook output")
        calls = [
            ("icm_route", {"query": query}),
            ("icm_search", {"query": private}),
            ("icm_read_section", {"id": "personal/preferences.md#0"}),
            ("icm_read_section", {"id": "personal/preferences.md#0", "include_private": True}),
        ]
        lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                             "params": {"name": name, "arguments": args}})
                 for i, (name, args) in enumerate(calls, 1)]
        answers = run(*opts, "mcp", stdin="\n".join(lines) + "\n").splitlines()
        route, search, hidden, explicit = [json.loads(x)["result"] for x in answers]
        check(route["structuredContent"]["contexte"] == ctx, "MCP route differs")
        check("personal/" not in json.dumps(search["structuredContent"]), "Private search result")
        check(hidden["isError"] and "Alex" not in json.dumps(hidden), "Private read did not fail closed")
        check("Alex" in explicit["structuredContent"]["body"], "Explicit private read failed")
        second = base / "new"
        run("init", second)
        run("--library", second, "--state", state, "route", private, code=2)
        run("--library", second, "index")
        run("--library", second, "doctor")
        check(not list(cwd.iterdir()) and not list(home.iterdir()), "Unexpected files outside the library and state")
        print(f"Installed CLI OK on {sys.platform} {sys.version.split()[0]} (hooks, MCP, isolated state)")


if __name__ == "__main__":
    main()
