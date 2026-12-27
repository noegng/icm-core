"""Library profile: the routing rules that belong to one library, not to the engine.

A profile lives next to the library as ``icm.toml``. Everything is optional;
the defaults are neutral English. Paths and prefixes are relative to the
library root. Unknown keys are refused so that a typo never goes unnoticed.
"""

import re
import tomllib
from pathlib import Path

PROFILE_NAME = "icm.toml"

MESSAGES = {
    "private_note": "Card reserved for explicit requests.",
    "scope_over_budget": "Mandatory rules exceed the budget. Raise the budget before acting.",
    "required_over_budget": "Mandatory mode or card exceeds the budget. Raise the budget before acting.",
    "resume_context": "Resume the active context",
    "help_header": "ICM modes · a command first, then an optional request.",
    "help_help": "List the modes, or /help followed by a mode name.",
    "help_quit": "Close the interactive shell.",
    "help_unknown": "Unknown mode. Available commands:",
    "help_card": "Card — ",
    "rules_label": "Rules",
}

HOOK = {
    "marker": "[ICM · pre-routed]",
    "header": "Context selected for this request. Follow the project rules and the task mandate.",
    "partial": "Partial coverage. Check the missing rules before acting.",
    "over_budget": "Over budget — ",
    "skip_prefixes": ["/", "<"],
    "ack": r"(?:ok|thanks|thank you|yes|no|continue|go on|go ahead|hi|hello)[.!? ]*",
    "force_prefix": "ICM",
}

DEFAULTS = {
    "version": 1,
    "budget": 2000,
    "root_on_miss": False,
    "private": [],
    "messages": {},
    "hook": {},
    "continuations": ["ok", "yes", "continue", "go on", "go ahead", "ok continue"],
    "status": {"phrases": [], "query": ""},
    "negation_domains": [],
    "ambiguous": [],
    "command_namespaces": [],
    "scoped_pins": [],
    "supplements": [],
    "cwd_hints": [],
}

_SECTION_KEYS = {
    "negation_domains": {"prefix", "terms"},
    "ambiguous": {"prefix", "pattern"},
    "command_namespaces": {"prefix", "restrict_to"},
    "scoped_pins": {"scope", "pin", "pattern", "weak_pattern"},
    "supplements": {"id", "commands"},
    "cwd_hints": {"path", "append", "unless", "skip_prefix"},
}


class ProfileError(ValueError):
    pass


def _strings(value, where):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ProfileError(f"{where}: expected a list of strings")
    return value


class Profile:
    """Validated profile. Regular expressions are compiled once."""

    def __init__(self, data=None, source="<defaults>"):
        try:
            self._load(data, source)
        except ProfileError:
            raise
        except re.error as exc:
            raise ProfileError(f"{source}: invalid regular expression {str(exc.pattern)[:80]!r}: {exc}") from None
        except KeyError as exc:
            raise ProfileError(f"{source}: missing required key {exc.args[0]!r}") from None
        except (TypeError, AttributeError) as exc:
            raise ProfileError(f"{source}: wrong value type ({exc})") from None

    def _load(self, data, source):
        data = dict(data or {})
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise ProfileError(f"{source}: unknown keys {sorted(unknown)}")
        merged = {**DEFAULTS, **data}
        if type(merged["version"]) is not int or merged["version"] != 1:
            raise ProfileError(f"{source}: unsupported profile version {merged['version']!r}")
        if type(merged["budget"]) is not int or merged["budget"] < 1:
            raise ProfileError(f"{source}: budget must be a positive integer")
        for table in ("messages", "hook", "status"):
            if not isinstance(merged[table], dict):
                raise ProfileError(f"{source}: {table} must be a table")
        for table, defaults in (("messages", MESSAGES), ("hook", HOOK)):
            for key, value in merged[table].items():
                expected = type(defaults.get(key, ""))
                if not isinstance(value, expected) or (expected is list and not all(isinstance(v, str) for v in value)):
                    raise ProfileError(f"{source}: {table}.{key} must be a {'list of strings' if expected is list else 'string'}")
        self.source = source
        self.budget = merged["budget"]
        self.root_on_miss = merged["root_on_miss"]
        if type(self.root_on_miss) is not bool:
            raise ProfileError(f"{source}: root_on_miss must be a boolean")
        self.private = tuple(_strings(merged["private"], "private"))
        for prefix in self.private:
            if ("\\" in prefix or ":" in prefix or prefix.strip() != prefix
                    or any(p in {"", ".", ".."} for p in prefix.removesuffix("/").split("/"))):
                raise ProfileError(f"{source}: private prefixes must be relative paths with forward slashes")
        bad = set(merged["messages"]) - set(MESSAGES)
        if bad:
            raise ProfileError(f"{source}: unknown messages {sorted(bad)}")
        self.messages = {**MESSAGES, **merged["messages"]}
        bad = set(merged["hook"]) - set(HOOK)
        if bad:
            raise ProfileError(f"{source}: unknown hook settings {sorted(bad)}")
        self.hook = {**HOOK, **merged["hook"]}
        self.hook_ack = re.compile(self.hook["ack"], re.I)
        self.continuations = set(_strings(merged["continuations"], "continuations"))
        status = merged["status"]
        if set(status) - {"phrases", "query"}:
            raise ProfileError(f"{source}: status accepts phrases and query")
        self.status_phrases = set(_strings(status.get("phrases", []), "status.phrases"))
        self.status_query = status.get("query", "")
        for name, keys in _SECTION_KEYS.items():
            items = merged[name]
            if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                raise ProfileError(f"{source}: {name} must be an array of tables")
            for item in items:
                if set(item) - keys:
                    raise ProfileError(f"{source}: {name} accepts {sorted(keys)}")
        self.negation_domains = [
            (d["prefix"], negation_pattern(_strings(d["terms"], "negation_domains.terms")))
            for d in merged["negation_domains"]
        ]
        self.ambiguous = [(a["prefix"], re.compile(a["pattern"])) for a in merged["ambiguous"]]
        self.command_namespaces = [(c["prefix"], c["restrict_to"]) for c in merged["command_namespaces"]]
        self.scoped_pins = [
            {
                "scope": p["scope"],
                "pin": p["pin"],
                "pattern": re.compile(p["pattern"]),
                "weak_pattern": re.compile(p["weak_pattern"]) if p.get("weak_pattern") else None,
            }
            for p in merged["scoped_pins"]
        ]
        self.supplements = [(s["id"], set(_strings(s.get("commands", []), "supplements.commands")))
                            for s in merged["supplements"]]
        self.cwd_hints = [
            {
                "path": h["path"],
                "append": h["append"],
                "unless": re.compile(h["unless"], re.I) if h.get("unless") else None,
                "skip_prefix": h.get("skip_prefix", ""),
            }
            for h in merged["cwd_hints"]
        ]

    @property
    def negated_prefixes(self):
        return tuple(prefix for prefix, _ in self.negation_domains)


def load(library):
    """Load ``icm.toml`` from the library root, or the neutral defaults."""
    path = Path(library) / PROFILE_NAME
    if path.is_symlink():
        raise ProfileError(f"{path}: profile must not be a symlink")
    if not path.is_file():
        return Profile()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{path}: {exc}") from None
    return Profile(data, str(path))


_DET = r"(?:(?:d|l)\s+|un|une|le|la|les|des|du|de|ce|cet|cette|mon|notre|a|an|the|this|that|any)\s+"


def negation_pattern(terms):
    """Local FR/EN negations of a domain, e.g. "not for a contest", "hors hackathon"."""
    target = "(?:" + "|".join(terms) + ")"
    return re.compile(
        rf"\b(?:"
        rf"(?:(?:ce\s+)?n\s+est|(?:ce\s+)?ne\s+sont|c\s+est)?\s*pas\s+"
        rf"(?:(?:pour|dans|en|de|du|d|etre|faire|liee?s?\s+a)\s+)?(?:{_DET})*{target}"
        rf"|(?:hors|en\s+dehors)\s+(?:contexte\s+)?(?:(?:de|du|des|d)\s+)?(?:{_DET})*{target}"
        rf"|sans\s+(?:(?:aucun\s+)?(?:lien|rapport)\s+avec\s+)?(?:(?:etre|faire)\s+)?(?:{_DET})*{target}"
        rf"|rien\s+a\s+voir\s+avec\s+(?:{_DET})*{target}"
        rf"|ni\s+(?:{_DET})*{target}(?:\s+ni\s+(?:{_DET})*{target})*"
        rf"|non\s+{target}"
        rf"|(?:(?:this|it|that)\s+(?:is\s+not|isn\s+t|s\s+not)|not)\s+"
        rf"(?:(?:for|in|about)\s+)?(?:{_DET})*{target}"
        rf"|(?:without|no|outside(?:\s+of)?)\s+(?:{_DET})*{target}"
        rf"|neither\s+(?:{_DET})*{target}(?:\s+nor\s+(?:{_DET})*{target})*"
        rf")"
        rf"(?:\s+(?:ni|nor|or|ou)\s+(?:(?:pour|for|de|d)\s+)?(?:{_DET})*{target})*\b"
    )
