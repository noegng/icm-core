"""Read-only MCP server over stdio (JSON-RPC 2.0, one message per line).

Standard library only. Three tools: ``icm_route``, ``icm_search`` and
``icm_read_section``. The index is opened read-only and never refreshed here;
sections are read from the index by id, never from a client-supplied path.
"""

import json
import sys
from contextlib import closing

from . import __version__
from .app import Session

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_QUERY = 2000
MAX_ID = 300
MAX_BUDGET = 20000
MAX_LINE = 1_000_000  # characters of one JSON-RPC message; longer lines are refused
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
INSTRUCTIONS = (
    "ICM library, read-only. Call icm_route with /help to list modes. icm_route prepares a bounded "
    "context (parent rules + sections) for a request; icm_search ranks sections; icm_read_section "
    "reads one indexed section by id (e.g. folder/card.md#1) with its parent rules. Check the sources "
    "and the uncertainty notes before acting."
)
TOOLS = [
    {
        "name": "icm_route",
        "description": "Prepare a bounded context: selected sections with their parent rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Request, possibly with several intents"},
                "budget": {"type": "integer", "minimum": 1, "maximum": MAX_BUDGET,
                           "description": "Token budget (default: the library profile's budget)"},
                "include_private": {"type": "boolean", "default": False,
                                    "description": "Include private prefixes, on explicit user request only"},
            },
            "required": ["query"],
        },
        "annotations": READ_ONLY,
    },
    {
        "name": "icm_search",
        "description": "Rank indexed sections for a request (no section bodies).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language request"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
                "include_private": {"type": "boolean", "default": False,
                                    "description": "Include private prefixes, on explicit user request only"},
            },
            "required": ["query"],
        },
        "annotations": READ_ONLY,
    },
    {
        "name": "icm_read_section",
        "description": "Read one indexed section and, by default, its parent CONTEXT.md rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Indexed id, e.g. folder/card.md#0"},
                "include_parents": {"type": "boolean", "default": True},
                "include_private": {"type": "boolean", "default": False,
                                    "description": "Include private prefixes, on explicit user request only"},
            },
            "required": ["id"],
        },
        "annotations": READ_ONLY,
    },
]


class ToolError(Exception):
    pass


def _text(args, name, limit):
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} is empty")
    if len(value) > limit:
        raise ToolError(f"{name} too long (max {limit} characters)")
    return value.strip()


def _int(args, name, default, low, high):
    value = args.get(name, default)
    if type(value) is not int or not low <= value <= high:
        raise ToolError(f"{name} must be an integer between {low} and {high}")
    return value


def _bool(args, name, default):
    value = args.get(name, default)
    if type(value) is not bool:
        raise ToolError(f"{name} must be a boolean")
    return value


class Server:
    def __init__(self, session):
        self.session = session

    def _open(self):
        try:
            return self.session.open_router()
        except FileNotFoundError:
            raise ToolError("Index missing. Run `icm-core index` outside the server.") from None

    def _exclude(self, args):
        return () if _bool(args, "include_private", False) else self.session.profile.private

    def call(self, name, args):
        if not isinstance(args, dict):
            raise ToolError("arguments must be an object")
        if name == "icm_route":
            query = _text(args, "query", MAX_QUERY)
            budget = _int(args, "budget", self.session.profile.budget, 1, MAX_BUDGET)
            return self.session.route(query, budget, _bool(args, "include_private", False))
        if name == "icm_search":
            query = _text(args, "query", MAX_QUERY)
            limit = _int(args, "limit", 10, 1, 20)
            exclude = self._exclude(args)
            db, router, _ = self._open()
            with closing(db):
                return {"results": [
                    {**r, **{k: router.docs[r["id"]][k] for k in ("path", "title", "heading")}}
                    for r in router.rank(query, exclude=exclude)[:limit]
                ]}
        if name == "icm_read_section":
            key = _text(args, "id", MAX_ID)
            parents = _bool(args, "include_parents", True)
            exclude = self._exclude(args)
            if exclude and key.startswith(exclude):
                # Same answer as a missing id: the server does not confirm private sections exist.
                raise ToolError(f"Unknown section: {key}")
            db, _, _ = self._open()
            with closing(db):
                row = db.execute("SELECT data FROM docs WHERE id=?", (key,)).fetchone()
            if row is None:
                raise ToolError(f"Unknown section: {key}")
            doc = json.loads(row[0])
            out = {"id": key, **{k: doc[k] for k in ("path", "title", "heading")}, "body": doc["body"]}
            if parents:
                out["parents"] = [{"path": p, "rules": r} for p, r in doc["parents"]]
            return out
        raise ToolError(f"Unknown tool: {name}")

    def handle(self, message):
        """Return the reply for one JSON-RPC message, or None for notifications."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
            return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
        method, params, mid = message["method"], message.get("params", {}), message.get("id")
        if "id" not in message:
            return None
        if method == "initialize":
            asked = params.get("protocolVersion") if isinstance(params, dict) else None
            return _result(mid, {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "icm-core", "version": __version__},
                "instructions": INSTRUCTIONS,
            })
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": TOOLS})
        if method == "tools/call":
            if not isinstance(params, dict):
                return _error(mid, -32602, "Invalid params")
            try:
                data = self.call(params.get("name"), params.get("arguments") or {})
            except ToolError as exc:
                return _result(mid, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
            except Exception as exc:  # report, never crash the transport
                return _result(mid, {"content": [{"type": "text", "text": f"Internal error: {type(exc).__name__}"}],
                                     "isError": True})
            return _result(mid, {
                "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                "structuredContent": data,
                "isError": False,
            })
        return _error(mid, -32601, f"Method not found: {method}")


def _result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(session, stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    server = Server(session)
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            break
        if len(line) > MAX_LINE:
            # Drop the rest of the oversized message without holding it in memory.
            while line and not line.endswith("\n"):
                line = stdin.readline(MAX_LINE)
            reply = _error(None, -32700, f"Parse error: message longer than {MAX_LINE} characters")
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
            continue
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            reply = _error(None, -32700, "Parse error")
        else:
            reply = server.handle(message)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
