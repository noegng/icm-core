"""Diagnose an ICM Core setup without writing anything.

Each finding has an area, a state (ok, info, warning, error), a message and,
when something is wrong, the fix. Configuration files are searched for ICM
Core entries but their content is never printed. Exit code 1 on any error.
"""

import io
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import __version__, backends, capacity, coverage, integrate, lint, store
from .app import Session, SetupError
from .mcp_server import Server

OK, INFO, WARN, ERROR = "ok", "info", "warning", "error"


def finding(area, state, text, fix=None):
    return {"area": area, "state": state, "text": text, "fix": fix}


def run(library=None, state=None, home=None, routing=False, cover=False, as_of=None, private=False):
    out = [finding("python", OK if sys.version_info >= (3, 11) else ERROR,
                   f"Python {sys.version.split()[0]}, ICM Core {__version__}",
                   None if sys.version_info >= (3, 11) else "Use Python 3.11 or newer")]
    try:
        session = Session(library, state)
    except (SetupError, ValueError) as exc:
        out.append(finding("library", ERROR, str(exc), "icm-core init DIR, then pass --library DIR"))
        return out
    out.append(finding("library", OK, f"Library found ({session.library.name})"))
    out.append(finding("profile", OK, "Profile icm.toml loaded" if session.profile.source != "<defaults>"
                       else "No icm.toml: neutral defaults"))
    if session.profile.private:
        out.append(finding("profile", INFO, f"{len(session.profile.private)} private prefix(es) excluded "
                           "from hooks and default routing"))
    # E5 and token counter
    e5 = backends.e5_available()
    if e5:
        out.append(finding("backend", OK, "E5 encoder available"))
    else:
        out.append(finding("backend", INFO, "E5 encoder not available: lexical routing only",
                           "Optional: pip install 'icm-core[e5]' && icm-core setup-model"))
    name = backends.counter()[1]
    out.append(finding("tokens", OK if name == "o200k" else INFO,
                       "Exact o200k token counts" if name == "o200k" else "Token counts are estimates (x1.1 margin)",
                       None if name == "o200k" else "Optional: pip install 'icm-core[tokens]' && icm-core setup-model"))
    # Index
    if not session.index_path.is_file():
        out.append(finding("index", ERROR, "Index missing: routing cannot answer", "icm-core index"))
    else:
        try:
            with closing(store.connect(session.index_path, read_only=True)) as db:
                healthy = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                fresh = session.freshness(db)
        except (sqlite3.Error, ValueError) as exc:
            out.append(finding("index", ERROR, f"Index unreadable or library invalid: {exc}",
                               "icm-core check, then icm-core index"))
        else:
            if not healthy:
                out.append(finding("index", ERROR, "Index damaged", "delete the index file, then icm-core index"))
            elif fresh["late"] or fresh["stale_catalogs"] or fresh["anchors_late"]:
                if fresh["anchors_late"]:
                    out.append(finding("index", WARN, "Negative anchors changed since the last index",
                                       "icm-core index"))
                if fresh["late"] or fresh["stale_catalogs"]:
                    out.append(finding("index", WARN, f"{fresh['late']} section(s) and {fresh['stale_catalogs']} "
                                       "catalogue(s) behind the library", "icm-core index"))
            else:
                out.append(finding("index", OK, f"Up to date, {fresh['sections']} sections, backend {fresh['backend']}"))
                if fresh["backend"] == "e5" and not e5:
                    out.append(finding("index", WARN, "Index built with E5 but E5 is unavailable: lexical fallback",
                                       "Install the e5 extra, or icm-core index --backend lexical"))
            if healthy:
                try:
                    out.extend(capacity.run(session, finding, WARN, OK))
                except (sqlite3.Error, ValueError) as exc:
                    out.append(finding("budget", ERROR, f"Budget check failed: {exc}", "icm-core index"))
            if routing and healthy:
                try:
                    out.extend(lint.run(session, finding, WARN, INFO, OK))
                except (sqlite3.Error, ValueError) as exc:
                    out.append(finding("routing", ERROR, f"Routing lint failed: {exc}", "icm-core index"))
            # MCP self-test, in process: initialize, list tools, route /help.
            server = Server(session)
            init = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2025-06-18"}})
            tools = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            call = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                  "params": {"name": "icm_route", "arguments": {"query": "/help"}}})
            good = ("result" in init and len(tools.get("result", {}).get("tools", [])) == 3
                    and "result" in call and not call["result"].get("isError"))
            out.append(finding("mcp", OK if good else ERROR, "MCP server answers initialize, tools/list and icm_route"
                               if good else "MCP server self-test failed", None if good else "icm-core index, then retry"))
    if cover:
        try:
            out.extend(coverage.run(session, as_of, private))
        except (OSError, ValueError) as exc:
            out.append(finding("coverage", ERROR, f"Coverage check failed: {exc}", "icm-core check"))
    if home:
        found = integrate.status(home)
        for client, files in found.items():
            fix = None if files else (f"icm-core integrate {client}" if client == "hermes"
                                      else f"icm-core integrate {client} --home DIR --write")
            out.append(finding("clients", OK if files else INFO,
                               f"{client}: ICM Core referenced in {', '.join(files)}" if files
                               else f"{client}: no ICM Core entry", fix))
        out.append(finding("clients", INFO,
                           "Hooks are detected, not executed. Hermes checks only direct block-mapping "
                           "mcp_servers.icm-core (limited YAML subset). T3 Code settings are not visible here."))
    return out


def main(library=None, state=None, home=None, as_json=False, stream=None, routing=False, cover=False,
         as_of=None, private=False):
    stream = stream or sys.stdout
    findings = run(library, state, home, routing, cover, as_of, private)
    if as_json:
        stream.write(json.dumps(findings, ensure_ascii=False, indent=2) + "\n")
    else:
        buf = io.StringIO()
        for f in findings:
            buf.write(f"{f['state']:<8} {f['area']:<8} {f['text']}\n")
            if f["fix"]:
                buf.write(f"{'':<17} fix: {f['fix']}\n")
        stream.write(buf.getvalue())
    return 1 if any(f["state"] == ERROR for f in findings) else 0


def home_default():
    return str(Path.home())
