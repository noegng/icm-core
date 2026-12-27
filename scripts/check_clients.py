#!/usr/bin/env python3
"""Check that real clients discover the ICM Core MCP server, in throwaway profiles.

Uses a temporary HOME, CODEX_HOME and CLAUDE_CONFIG_DIR: the real profiles are
never read or written. No conversation and no model call is started.

* Codex: ``codex mcp add`` then ``codex app-server`` → ``mcpServerStatus/list``
  must list the three tools.
* Claude Code: ``claude mcp add`` then ``claude mcp get`` must report Connected.
* Optional: the official MCP Python SDK client, when ``ICM_MCP_SDK_PYTHON``
  points to a Python that has the ``mcp`` package.

Exit 0 when every available client passed; 1 on failure; 75 if a client is missing.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
LAUNCHER = CORE / "bin" / "icm-core"
TOOLS = {"icm_route", "icm_search", "icm_read_section"}

SDK_PROBE = r"""
import asyncio, json, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(command=sys.argv[1], args=sys.argv[2:])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = sorted(t.name for t in (await s.list_tools()).tools)
            res = await s.call_tool("icm_route", {"query": "Deploy to production tonight"})
            print(json.dumps({"tools": tools, "error": getattr(res, "is_error", getattr(res, "isError", None)), "text": res.content[0].text[:200]}))

asyncio.run(main())
"""


def read_reply(stream, request_id):
    for line in stream:
        reply = json.loads(line)
        if reply.get("id") != request_id:
            continue
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply
    raise RuntimeError("Codex closed the stream")


def main():
    missing = [cli for cli in ("codex", "claude") if not shutil.which(cli)]
    if missing:
        print("Clients missing:", ", ".join(missing))
        return 75
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        project = home / "demo"
        project.mkdir()
        (home / ".codex").mkdir()
        (home / ".claude").mkdir()
        library = home / "icm-lib"  # not "library": macOS folds it onto ~/Library
        env = {
            "PATH": os.environ["PATH"], "HOME": str(home), "CODEX_HOME": str(home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1", "DISABLE_TELEMETRY": "1", "LANG": "en_US.UTF-8",
        }
        server = [sys.executable, "-I", str(LAUNCHER), "mcp", "--library", str(library)]

        def run(*cmd):
            return subprocess.run(cmd, cwd=project, env=env, capture_output=True, timeout=60, check=True,
                                  text=True).stdout

        run(sys.executable, "-I", str(LAUNCHER), "init", str(library), "--example")
        run(sys.executable, "-I", str(LAUNCHER), "--library", str(library), "index")
        for cli in ("codex", "claude"):
            print(run(cli, "--version").strip())
            run(cli, "mcp", "add", "icm-core", "--", *server)

        messages = [
            {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "icm-core-check", "title": "ICM", "version": "1"}}},
            {"method": "initialized", "params": {}},
            {"id": 2, "method": "mcpServerStatus/list", "params": {}},
        ]

        def timeout_handler(*_):
            raise TimeoutError("Codex did not answer in time")

        signal.signal(signal.SIGALRM, timeout_handler)
        with subprocess.Popen(["codex", "app-server"], cwd=project, env=env, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            signal.alarm(60)
            try:
                for msg in messages:
                    proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
                    proc.stdin.flush()
                    if "id" in msg:
                        status = read_reply(proc.stdout, msg["id"])
            finally:
                signal.alarm(0)
                proc.terminate()
        entry = next((s for s in status["result"]["data"] if s["name"] == "icm-core"), None)
        if entry is None or set(entry["tools"]) != TOOLS:
            print("Codex did not list the three tools:", entry and list(entry["tools"]))
            return 1
        print("Codex: three MCP tools discovered.")
        result = run("claude", "mcp", "get", "icm-core")
        if "Connected" not in result:
            print("Claude Code did not connect:", result[-300:])
            return 1
        print("Claude Code: MCP server connected.")
        sdk = os.environ.get("ICM_MCP_SDK_PYTHON")
        if sdk:
            out = subprocess.run([sdk, "-c", SDK_PROBE, *server], capture_output=True, text=True, timeout=60,
                                 env=env, check=True).stdout
            data = json.loads(out)
            if data["tools"] != sorted(TOOLS) or data["error"] or "operations/deploy.md" not in data["text"]:
                print("MCP Python SDK client disagreed:", data)
                return 1
            print("MCP Python SDK: initialize, list_tools and call_tool OK.")
        print("clients OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
