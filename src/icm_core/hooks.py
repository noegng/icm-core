"""Pre-routing hooks: add the selected rules to the first model request.

* Claude Code and Codex: ``UserPromptSubmit`` (JSON on stdin, JSON on stdout).
* Antigravity CLI: ``PreInvocation`` with ``injectSteps``.
* Hermes Agent: ``pre_llm_call`` (``extra.user_message`` in, ``{"context": ...}`` out).

The hook never reads transcripts, never writes, never logs the request and
reports refresh failures without paths. Unsafe state bindings stay silent.
"""

import json
import re
import sqlite3
import sys
from pathlib import Path

from .app import Session
from .maintenance import UnsafeState

EVENT = "UserPromptSubmit"
MAX_INPUT = 1_048_576
MAX_QUERY = 2000
_TOO_LONG = object()
LONG_NOTICE = "Request too long for this hook. Use icm-core route --json with the full request before acting."


def _hint_path(path):
    try:
        try:
            # Non-strict resolution can silently accept symlink loops.
            return path.resolve(strict=True)
        except FileNotFoundError:
            # Profiles may name directories that do not exist yet.
            return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def request(event, session):
    """Return the query, _TOO_LONG for an eligible oversized prompt, or None to skip."""
    if not isinstance(event, dict) or event.get("hook_event_name") != EVENT:
        return None
    text = event.get("prompt")
    if not isinstance(text, str):
        return None
    hook = session.profile.hook
    text = text.strip()
    forced = re.match(rf"^{re.escape(hook['force_prefix'])}(?:\s+|$)", text, re.I) if hook["force_prefix"] else None
    if forced:
        text = text[forced.end():].strip() or "/help"
    elif text.startswith(tuple(hook["skip_prefixes"])):
        return None
    if not text or session.profile.hook_ack.fullmatch(text) or hook["marker"] in text:
        return None
    # An omitted clause could change the rules required for the entire request.
    if len(text) > MAX_QUERY:
        return _TOO_LONG
    cwd = event.get("cwd")
    if isinstance(cwd, str) and cwd and session.profile.cwd_hints:
        current = _hint_path(Path(cwd))
        if current is None:
            return text
        for hint in session.profile.cwd_hints:
            base = _hint_path(session.library / hint["path"])
            if base is not None and current.is_relative_to(base):
                if hint["skip_prefix"] and text.startswith(hint["skip_prefix"]):
                    continue
                if hint["unless"] and hint["unless"].search(text):
                    continue
                for path, unless in hint.get("exceptions", ()):
                    excluded = _hint_path(session.library / path)
                    if excluded is None or (current.is_relative_to(excluded)
                                            and not (unless and unless.search(text))):
                        break
                else:
                    text += hint["append"]
    return text


def _injection(text):
    return {"hookSpecificOutput": {"hookEventName": EVENT, "additionalContext": text}}


def prepare(query, session):
    """Build the additional context for ``query`` (private prefixes excluded)."""
    if query is _TOO_LONG:
        return _injection(LONG_NOTICE)
    if not query:
        return None
    try:
        result = session.reader().route(query, withheld=False)
    except UnsafeState:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return _injection("ICM rules unavailable. Check access and run icm-core index --no-catalogs before acting.")
    if result.get("blocked"):
        return _injection(result["incertain"][0])
    body = result["contexte"]
    if not body and not result["hors_budget"]:
        return None
    hook = session.profile.hook
    lines = [hook["marker"], hook["header"]]
    if result["incertain"] or result["hors_budget"]:
        lines.append(hook["partial"])
    if result["hors_budget"]:
        lines.append(hook["over_budget"] + ", ".join(result["hors_budget"][:6]))
    if body:
        lines.append(body)
    return _injection("\n".join(lines))


def user_prompt_submit(event, session):
    return prepare(request(event, session), session)


def antigravity(event, session):
    if not isinstance(event, dict) or event.get("hookEventName") != "PreInvocation":
        return {}
    turn = event.get("invocationNum")
    if type(turn) is not int or turn != 0:
        return {}
    query = request({"hook_event_name": EVENT, "prompt": event.get("lastUserInput"), "cwd": event.get("cwd")},
                    session)
    result = prepare(query, session)
    if not result:
        return {}
    context = result["hookSpecificOutput"]["additionalContext"]
    return {"injectSteps": [{"systemMessage": {"systemMessage": context}}]}


def hermes(event, session):
    if not isinstance(event, dict) or event.get("hook_event_name") != "pre_llm_call":
        return None
    extra = event.get("extra")
    if not isinstance(extra, dict):
        return None
    prompt = extra.get("user_message")
    if not isinstance(prompt, str):
        return None
    # Ignore conversation_history and all other fields.
    query = request({"hook_event_name": EVENT, "prompt": prompt, "cwd": event.get("cwd")}, session)
    result = prepare(query, session)
    if not result:
        return None
    return {"context": result["hookSpecificOutput"]["additionalContext"]}


ADAPTERS = {"claude-code": user_prompt_submit, "codex": user_prompt_submit, "antigravity": antigravity,
            "hermes": hermes}


def main(client, library=None, state=None, stdin=None, stdout=None):
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout
    output = {} if client == "antigravity" else None
    try:
        raw = stdin.read(MAX_INPUT + 1)
        if len(raw) <= MAX_INPUT:
            session = Session(library, state)
            output = ADAPTERS[client](json.loads(raw), session) or output
    except Exception:  # a broken hook must never block the client
        pass
    if output is not None:
        stdout.write(json.dumps(output) + "\n")  # ASCII-only: safe on any code page
    return 0
