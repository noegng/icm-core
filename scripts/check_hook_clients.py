#!/usr/bin/env python3
"""Check that a real client sends the ICM Core context in its FIRST model request.

A throwaway HOME gets the hook through ``icm-core integrate --write``. The client
talks to a fake model API on 127.0.0.1 that records the first request and answers
with an error, so no model is called and nothing is billed. Real profiles are
never read or written.

    check_hook_clients.py claude      Claude Code, UserPromptSubmit
    check_hook_clients.py codex       Codex exec, UserPromptSubmit (needs hook trust)

Exit 0 on success, 1 when the context is missing, 75 when the client is absent.
"""

import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
LAUNCHER = CORE / "bin" / "icm-core"
PROMPT = "A token leaked in the logs, what now?"
EXPECTED = "### development/security/secrets.md"
MARKER = "[ICM · pre-routed]"


class Probe(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        try:
            text = json.dumps(json.loads(raw), ensure_ascii=False)
        except ValueError:
            text = raw.decode("utf-8", "replace")
        if PROMPT in text and not self.server.observed:
            self.server.observed.append((text.count(MARKER), EXPECTED in text, "Alex" not in text))
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"type":"error","error":{"type":"invalid_request_error","message":"End of local test"}}')


def main():
    client = sys.argv[1] if len(sys.argv) > 1 else "claude"
    if client not in ("claude", "codex"):
        print("usage: check_hook_clients.py claude|codex")
        return 2
    if not shutil.which(client):
        print(f"{client} missing")
        return 75
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Probe) as api:
        home = Path(tmp).resolve()
        lib, project = home / "icm-lib", home / "project"
        project.mkdir()
        api.observed = []
        threading.Thread(target=api.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{api.server_port}"
        env = {"HOME": str(home), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"}
        core = [sys.executable, "-I", str(LAUNCHER)]
        subprocess.run([*core, "init", str(lib), "--example"], check=True, capture_output=True, env=env)
        subprocess.run([*core, "--library", str(lib), "index"], check=True, capture_output=True, env=env)
        integration = "claude-code" if client == "claude" else "codex"
        subprocess.run([*core, "--library", str(lib), "integrate", integration, "--home", str(home), "--write"],
                       check=True, capture_output=True, env=env)
        try:
            if client == "claude":
                env.update(CLAUDE_CONFIG_DIR=str(home / ".claude"), ANTHROPIC_API_KEY="local-test",
                           ANTHROPIC_BASE_URL=url, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                           DISABLE_AUTOUPDATER="1", DISABLE_TELEMETRY="1", API_TIMEOUT_MS="5000")
                cmd = ["claude", "-p", PROMPT, "--model", "sonnet", "--setting-sources", "user",
                       "--no-session-persistence", "--strict-mcp-config", "--tools", ""]
            else:
                env.update(CODEX_HOME=str(home / ".codex"), ICMTEST_KEY="local-test")
                provider = ('model_providers.icmtest={name="Local",base_url="' + url + '/v1",wire_api="responses",'
                            'env_key="ICMTEST_KEY",request_max_retries=0,stream_max_retries=0}')
                cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                       "-m", "gpt-5.4", "-c", 'model_provider="icmtest"', "-c", provider,
                       "-c", "analytics.enabled=false", PROMPT]
            subprocess.run(cmd, env=env, cwd=project, capture_output=True, timeout=60)
        finally:
            api.shutdown()
    if not api.observed:
        print(f"{client}: no request reached the fake API")
        return 1
    count, present, private_absent = api.observed[0]
    if (count, present, private_absent) != (1, True, True):
        print(f"{client}: first request marker×{count}, expected card {present}, private absent {private_absent}")
        return 1
    print(f"{client}: the first request carries the ICM Core context once, without private cards. hook OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
