"""Client integration snippets: print them, or write them into an explicit HOME.

Writing always needs ``--home``: ICM Core never edits a real profile by
default. Existing files are backed up once (``*.bak-icm-core``) and entries
are added only if missing, so the command is idempotent.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import icm_core

CLIENTS = ("claude-code", "codex", "antigravity", "t3", "hermes")
GROUP = "icm-core-preroute"


def base_command():
    """Command that runs this ICM Core, installed or from a source checkout."""
    package = Path(icm_core.__file__).resolve().parent
    launcher = package.parents[1] / "bin" / "icm-core"
    if "site-packages" in package.parts or not launcher.is_file():
        return [sys.executable, "-I", "-m", "icm_core"]
    return [sys.executable, "-I", str(launcher)]


def commands(library, state=None):
    lib = ["--library", str(Path(library).resolve())]
    if state is not None:
        # Hooks and MCP must read the index that `index --state` wrote.
        lib += ["--state", str(Path(state).resolve())]
    base = base_command()
    return {
        "mcp": base + ["mcp"] + lib,
        "hook-claude-code": base + ["hook", "claude-code"] + lib,
        "hook-codex": base + ["hook", "codex"] + lib,
        "hook-antigravity": base + ["hook", "antigravity"] + lib,
        "hook-hermes": base + ["hook", "hermes"] + lib,
    }


def shell_join(command, windows=os.name == "nt"):
    """Quote a command for the client's shell: cmd.exe does not understand POSIX quotes."""
    return subprocess.list2cmdline(command) if windows else shlex.join(command)


def _hook_group(command, timeout=10):
    return {"hooks": [{"type": "command", "command": shell_join(command), "timeout": timeout}]}


def plan(client, library, home, state=None, *, yaml=None):
    """Return a list of (path, kind, payload) edits and a human summary."""
    if yaml is not None and (client != "hermes" or yaml not in ("mcp", "hook")):
        raise ValueError("--yaml requires integrate hermes and a choice of mcp or hook")
    home = Path(home).expanduser()
    cmd = commands(library, state)
    if client == "claude-code":
        return [(home / ".claude" / "settings.json", "json-hook", ("UserPromptSubmit", _hook_group(cmd["hook-claude-code"])))], [
            "Claude Code: UserPromptSubmit hook in ~/.claude/settings.json",
            "MCP: claude mcp add --scope user icm-core -- " + shell_join(cmd["mcp"]),
        ]
    if client == "codex":
        server = {"command": cmd["mcp"][0], "args": cmd["mcp"][1:]}
        return [
            (home / ".codex" / "hooks.json", "json-hook", ("UserPromptSubmit", _hook_group(cmd["hook-codex"], 4))),
            (home / ".codex" / "config.toml", "toml-mcp", server),
        ], [
            "Codex: UserPromptSubmit hook in ~/.codex/hooks.json (trust it with /hooks)",
            "Codex: [mcp_servers.icm-core] in ~/.codex/config.toml",
        ]
    if client == "antigravity":
        entry = {"PreInvocation": [{"type": "command", "command": shell_join(cmd["hook-antigravity"]), "timeout": 5}]}
        return [(home / ".gemini" / "config" / "hooks.json", "json-group", (GROUP, entry))], [
            f"Antigravity CLI: '{GROUP}' PreInvocation group in ~/.gemini/config/hooks.json",
        ]
    if client == "t3":
        server = {"type": "stdio", "command": cmd["mcp"][0], "args": cmd["mcp"][1:]}
        return [], [
            "T3 Code: register this stdio MCP server in the T3 environment settings (no file is written):",
            json.dumps({"icm-core": server}, indent=2),
        ]
    if client == "hermes":
        command, args = cmd["mcp"][0], cmd["mcp"][1:]
        mcp_yaml = "\n".join([
            "mcp_servers:",
            "  icm-core:",
            f"    command: {json.dumps(command, ensure_ascii=False)}",
            f"    args: {json.dumps(args, ensure_ascii=False)}",
        ])
        hook_yaml = "\n".join([
            "hooks:",
            "  pre_llm_call:",
            f"    - command: {json.dumps(shell_join(cmd['hook-hermes']), ensure_ascii=False)}",
            "      timeout: 10",
        ])
        if yaml is not None:
            fragment = mcp_yaml if yaml == "mcp" else hook_yaml
            # Hermes substitutes environment references even inside quoted YAML.
            if "${" in fragment:
                raise ValueError("Hermes may expand environment references in paths. "
                                 "Use paths without ${...} for --yaml.")
            # YAML can reject or fold characters that JSON emits literally, notably NEL.
            fragment = re.sub(r"[\x7f-\x9f\u2028\u2029\ufffe\uffff]",
                              lambda match: f"\\u{ord(match[0]):04x}", fragment)
            return [], [fragment]
        # Keep --args last: Hermes parses it with argparse.REMAINDER.
        add_cmd = f"hermes mcp add icm-core --command {shell_join([command])} --args {shell_join(args)}"
        return [], [
            "Hermes Agent: add this MCP server to ~/.hermes/config.yaml (no file is written):",
            mcp_yaml,
            "Or run:",
            add_cmd,
            "",
            "Optional pre_llm_call hook (add separately to ~/.hermes/config.yaml):",
            hook_yaml,
        ]
    raise ValueError(f"Unknown client {client!r}: choose {', '.join(CLIENTS)}")


def _load_json(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def _inside(path, home):
    """Refuse a target that resolves outside ``home`` (symlinked file or folder)."""
    root = Path(home).expanduser().resolve()
    for target in (path, path.with_name(path.name + ".bak-icm-core")):
        real = target.resolve()
        if real != root and root not in real.parents:
            raise ValueError(f"{target} resolves to {real}, outside --home {root}: refusing to write")


def _table(data, key, kind, path):
    value = data.setdefault(key, kind())
    if not isinstance(value, kind):
        raise ValueError(f"{path}: {key!r} must be a JSON {'object' if kind is dict else 'array'}")
    return value


def _backup(path):
    if path.exists():
        backup = path.with_name(path.name + ".bak-icm-core")
        if not backup.exists():
            shutil.copy2(path, backup)


def _toml_value(value):
    """Quote a command string or argument list without UTF-16 surrogate escapes."""
    # TOML allows literal Unicode scalar values but forbids a literal DEL.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def apply(edits, home):
    """Validate all planned files before writing any of them or their backups."""
    pending = {}
    for path, kind, payload in edits:
        _inside(path, home)
        if kind in ("json-hook", "json-group"):
            data = json.loads(pending[path]) if path in pending else _load_json(path)
            if kind == "json-hook":
                event, group = payload
                hooks = _table(data, "hooks", dict, path)
                groups = _table(hooks, event, list, path)
                if group in groups:
                    continue
                groups.append(group)
            else:
                name, entry = payload
                if data.get(name) == entry:
                    continue
                if name in data:
                    raise ValueError(f"{path}: a '{name}' entry already exists with other values; "
                                     "remove it to let ICM Core write its own")
                data[name] = entry
            pending[path] = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        elif kind == "toml-mcp":
            text = pending.get(path)
            if text is None:
                text = path.read_text(encoding="utf-8") if path.exists() else ""
            servers = tomllib.loads(text).get("mcp_servers", {})
            if not isinstance(servers, dict):
                raise ValueError(f"{path}: mcp_servers must be a table")
            current = servers.get("icm-core")
            if current == payload:
                continue
            if current is not None:
                raise ValueError(f"{path}: an [mcp_servers.icm-core] entry already exists with other values")
            block = (
                "\n[mcp_servers.icm-core]\n"
                f"command = {_toml_value(payload['command'])}\n"
                f"args = {_toml_value(payload['args'])}\n"
            )
            try:
                tomllib.loads(text + block)  # check before touching the file
            except tomllib.TOMLDecodeError as exc:
                raise ValueError(f"{path}: cannot add [mcp_servers.icm-core] here ({exc}); "
                                 "add it by hand from `integrate codex` without --write") from exc
            pending[path] = text + block

    for content in pending.values():
        content.encode("utf-8")  # Reject unpaired surrogates before opening any output file.
    for path, content in pending.items():
        _inside(path, home)
        _backup(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return list(pending)


_YAML_KEY = re.compile(r"""^(?:"([^"]+)"|'([^']+)'|([^\s:#][^:]*?))\s*:(?:\s|$)""")


def _yaml_key(stripped):
    if not stripped or stripped[0] in "#[{|>" or stripped == "-" or stripped.startswith("- "):
        return None
    match = _YAML_KEY.match(stripped)
    if not match:
        return None
    key = match.group(1) or match.group(2) or match.group(3)
    rest = stripped[match.end():].strip()
    if rest.startswith("#"):
        rest = ""
    return key, rest


def _has_hermes_mcp_server(text):
    """Detect a direct ``mcp_servers.icm-core`` block-mapping key without a full YAML parser."""
    in_mcp = False
    child_indent = None
    seen = False
    for line in text.lstrip("\ufeff").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        body = line.lstrip(" ")
        if body.startswith("\t"):
            if in_mcp:
                return False
            continue
        indent = len(line) - len(body)
        if indent == 0:
            if re.match(r"^\.\.\.(?:\s|$)", body) or (seen and re.match(r"^---(?:\s|$)", body)):
                return False
            if re.match(r"^---(?:\s|$)", body):
                seen = True
                continue
            in_mcp = False
            child_indent = None
            seen = True
            if _yaml_key(body) == ("mcp_servers", ""):
                in_mcp = True
            continue
        seen = True
        if not in_mcp:
            continue
        if child_indent is None:
            if body == "-" or body.startswith("- "):
                in_mcp = False
                continue
            child_indent = indent
        if indent < child_indent:
            in_mcp = False
            child_indent = None
            continue
        if indent > child_indent:
            continue
        parsed = _yaml_key(body)
        if parsed is None:
            in_mcp = False
            child_indent = None
            continue
        if parsed[0] == "icm-core":
            return True
    return False


def status(home):
    """Which clients reference ICM Core under ``home``. Never returns file contents."""
    home = Path(home)
    out = {}
    probes = {
        "claude-code": [home / ".claude" / "settings.json"],
        "codex": [home / ".codex" / "hooks.json", home / ".codex" / "config.toml"],
        "antigravity": [home / ".gemini" / "config" / "hooks.json"],
    }
    for client, paths in probes.items():
        found = []
        for path in paths:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if "icm_core" in text or "icm-core" in text:
                found.append(path.name)
        out[client] = found
    hermes_config = home / ".hermes" / "config.yaml"
    hermes_found = []
    try:
        text = hermes_config.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        pass
    else:
        if _has_hermes_mcp_server(text):
            hermes_found.append(hermes_config.name)
    out["hermes"] = hermes_found
    return out
