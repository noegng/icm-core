"""Library profile: the routing rules that belong to one library, not to the engine.

A profile lives next to the library as ``icm.toml``. Everything is optional;
the defaults are neutral English. Paths and prefixes are relative to the
library root. Unknown keys are refused so that a typo never goes unnoticed.
"""

import hashlib
import json
import math
import re
import tomllib
from pathlib import Path

from . import negation
from .lifecycle import SELECTIONS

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
    "hint_header": "Candidates not loaded (read one with icm_read_section if it fits):",
    "hint_phrasing": "e.g.",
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

# Generic out-of-domain prototypes. A purely implicit (intent) match must beat the
# closest of them by a margin, so chit-chat never reaches a card through an intent.
NEGATIVE_ANCHORS = (
    "write a poem about the sea",
    "tell me a joke",
    "what is the weather like today",
    "translate this sentence into Spanish",
    "give me a recipe for pancakes",
    "who won the football match last night",
    "recommend a good movie to watch",
    "explain how black holes form",
    "plan a weekend trip to the mountains",
    "what time is it in Tokyo",
    "écris un poème sur l'automne",
    "raconte-moi une blague",
    "quel temps fait-il aujourd'hui",
    "donne-moi une recette de crêpes",
)

INTENTS = {"negative_anchors": [], "default_anchors": True, "menu": False}
AUTO_WEAK = {"enabled": False, "share": 0.5, "min_folders": 3}
FALLBACK = {"kind": "none", "command": [], "model_dir": "", "model": "", "mode": "fallback",
            "top_k": 5, "timeout": 2.0, "min_score": 0.5, "margin": 0.1}
LIFECYCLE = {"selection": "dated"}
NEGATIONS = ("local", "extended")
FALLBACK_KINDS = ("none", "command", "cross-encoder", "logistic")
FALLBACK_MODES = ("fallback", "select")

DEFAULTS = {
    "compact": {},
    "version": 1,
    "budget": 2000,
    "root_on_miss": False,
    "hint_on_miss": False,
    "atlas3": False,
    "hint_count": 3,
    "compiled": "icm.compiled.json",
    "intents": {},
    "auto_weak": {},
    "fallback": {},
    "lifecycle": {},
    "private": [],
    "messages": {},
    "hook": {},
    "continuations": ["ok", "yes", "continue", "go on", "go ahead", "ok continue"],
    "status": {"phrases": [], "query": ""},
    "negation": "local",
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
    "cwd_hints": {"path", "append", "unless", "skip_prefix", "exceptions"},
}


class ProfileError(ValueError):
    public_message = "Invalid library profile. Check icm.toml and its permissions."


class OptionError(ProfileError):
    """Fixed option diagnostics with no source paths, patterns or configured values."""

    def __init__(self, source, message):
        super().__init__(f"{source}: {message}")
        self.public_message = message


def _strings(value, where):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ProfileError(f"{where}: expected a list of strings")
    return value


def _cwd_exceptions(items, source):
    where = f"{source}: cwd_hints.exceptions"
    if not isinstance(items, list):
        raise ProfileError(f"{where} must be an array of tables")
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"path", "unless"}:
            raise ProfileError(f"{where} expects tables with path and optional unless")
        path = item.get("path")
        if not isinstance(path, str) or not re.match(r"^(?![/\\]|[A-Za-z]:)(?![\s\S]*[\x00\r\n])\S", path):
            raise ProfileError(f"{where} requires a relative path")
        pattern = item.get("unless", "")
        if not isinstance(pattern, str):
            raise ProfileError(f"{where}.unless must be a string")
        result.append((path, re.compile(pattern, re.I) if pattern else None))
    return result


def _relative(path):
    return (isinstance(path, str) and path.strip() == path and "\\" not in path and ":" not in path
            and not path.startswith("/") and all(p not in {"", ".", ".."} for p in path.split("/")))


def _table(value, defaults, source, name):
    """Merge a table over its defaults; refuse unknown keys and wrong types (int accepted for float)."""
    bad = set(value) - set(defaults)
    if bad:
        raise ProfileError(f"{source}: {name} accepts {sorted(defaults)}")
    out = {**defaults, **value}
    for key, default in defaults.items():
        kind = type(default)
        ok = (type(out[key]) is kind or (kind is float and type(out[key]) is int))
        if not ok:
            raise ProfileError(f"{source}: {name}.{key} must be a {kind.__name__}")
    return out


def _compact(value, source):
    def line(v):
        return isinstance(v, str) and not re.search(r"[\r\n\x00\u2028\u2029]", v)

    if (not isinstance(value, dict) or value.keys() - {"label", "help", "forms"}
            or not line(value.get("label")) or not value["label"].strip()
            or not line(value.get("help", ""))
            or (value.get("help") and not value["help"].strip())
            or not isinstance(value.get("forms", {}), dict)):
        raise ProfileError(f"{source}: invalid compact settings")
    for key, form in value.get("forms", {}).items():
        if (not line(key) or not key.strip() or not isinstance(form, dict)
                or form.keys() != {"text", "digest"} or not isinstance(form["text"], str)
                or not form["text"].strip() or "\x00" in form["text"]
                or not isinstance(form["digest"], str)
                or not re.fullmatch("[0-9a-f]{64}", form["digest"])):
            raise ProfileError(f"{source}: invalid compact form")
    return value


def certified(form, key, body):
    data = json.dumps([key, body, form["text"]], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest() == form["digest"]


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
        self.compact = _compact(data["compact"], source) if "compact" in data else {}
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise ProfileError(f"{source}: unknown keys {sorted(unknown)}")
        merged = {**DEFAULTS, **data}
        if type(merged["version"]) is not int or merged["version"] != 1:
            raise ProfileError(f"{source}: unsupported profile version {merged['version']!r}")
        if type(merged["budget"]) is not int or merged["budget"] < 1:
            raise ProfileError(f"{source}: budget must be a positive integer")
        for table in ("messages", "hook", "status", "intents", "auto_weak", "fallback", "lifecycle"):
            if not isinstance(merged[table], dict):
                raise ProfileError(f"{source}: {table} must be a table")
        for table, defaults in (("messages", MESSAGES), ("hook", HOOK)):
            for key, value in merged[table].items():
                expected = type(defaults.get(key, ""))
                if not isinstance(value, expected) or (expected is list and not all(isinstance(v, str) for v in value)):
                    raise ProfileError(f"{source}: {table}.{key} must be a {'list of strings' if expected is list else 'string'}")
        self.settings = data
        self.source = source
        self.budget = merged["budget"]
        self.root_on_miss = merged["root_on_miss"]
        if type(self.root_on_miss) is not bool:
            raise ProfileError(f"{source}: root_on_miss must be a boolean")
        self.hint_on_miss = merged["hint_on_miss"]
        if type(self.hint_on_miss) is not bool:
            raise ProfileError(f"{source}: hint_on_miss must be a boolean")
        self.atlas3 = merged["atlas3"]
        if type(self.atlas3) is not bool:
            raise OptionError(source, "atlas3 must be a boolean")
        self.hint_count = merged["hint_count"]
        if type(self.hint_count) is not int or not 1 <= self.hint_count <= 5:
            raise ProfileError(f"{source}: hint_count must be an integer between 1 and 5")
        self.compiled = merged["compiled"]
        if not _relative(self.compiled) or not self.compiled.endswith(".json"):
            raise ProfileError(f"{source}: compiled must be a relative .json path inside the library")
        self.intents = _table(merged["intents"], INTENTS, source, "intents")
        _strings(self.intents["negative_anchors"], "intents.negative_anchors")
        self.anchors = tuple(dict.fromkeys(
            (list(NEGATIVE_ANCHORS) if self.intents["default_anchors"] else []) + self.intents["negative_anchors"]))
        self.auto_weak = _table(merged["auto_weak"], AUTO_WEAK, source, "auto_weak")
        if not 0 < self.auto_weak["share"] <= 1 or self.auto_weak["min_folders"] < 2:
            raise ProfileError(f"{source}: auto_weak needs 0 < share <= 1 and min_folders >= 2")
        self.fallback_explicit = frozenset(merged["fallback"])
        self.fallback = _table(merged["fallback"], FALLBACK, source, "fallback")
        fb = self.fallback
        if fb["kind"] not in FALLBACK_KINDS:
            raise ProfileError(f"{source}: fallback.kind must be one of {list(FALLBACK_KINDS)}")
        if fb["mode"] not in FALLBACK_MODES:
            raise ProfileError(f"{source}: fallback.mode must be one of {list(FALLBACK_MODES)}")
        if fb["mode"] == "select" and fb["kind"] != "logistic":
            raise ProfileError(f"{source}: fallback.mode = \"select\" requires kind = \"logistic\"")
        if self.atlas3 and fb["kind"] == "logistic" and fb["mode"] == "select":
            raise OptionError(
                source, "atlas3 cannot be combined with fallback.kind = \"logistic\" and fallback.mode = \"select\""
            )
        _strings(fb["command"], "fallback.command")
        if any(not arg for arg in fb["command"]):
            raise ProfileError(f"{source}: fallback.command entries must not be empty")
        if "\0" in fb["model"]:
            raise ProfileError(f"{source}: fallback.model must not contain NUL bytes")
        if not all(math.isfinite(fb[k]) for k in ("timeout", "min_score", "margin")) or \
                not math.isfinite(self.auto_weak["share"]):
            raise ProfileError(f"{source}: fallback and auto_weak numbers must be finite")
        if fb["kind"] == "command" and not fb["command"]:
            raise ProfileError(f"{source}: fallback.command is required with kind = \"command\"")
        if fb["kind"] == "cross-encoder" and not fb["model_dir"]:
            raise ProfileError(f"{source}: fallback.model_dir is required with kind = \"cross-encoder\"")
        if fb["kind"] == "logistic" and not fb["model"].strip():
            raise ProfileError(f"{source}: fallback.model is required with kind = \"logistic\"")
        if fb["kind"] == "logistic" and "min_score" in self.fallback_explicit and not 0.0 <= fb["min_score"] <= 1.0:
            raise ProfileError(f"{source}: fallback.min_score must be between 0 and 1 with kind = \"logistic\"")
        if not 1 <= fb["top_k"] <= 10 or not 0 < fb["timeout"] <= 10 or fb["margin"] < 0:
            raise ProfileError(f"{source}: fallback needs 1 <= top_k <= 10, 0 < timeout <= 10 and margin >= 0")
        self.lifecycle = _table(merged["lifecycle"], LIFECYCLE, source, "lifecycle")
        if self.lifecycle["selection"] not in SELECTIONS:
            raise ProfileError(f"{source}: lifecycle.selection must be one of {list(SELECTIONS)}")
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
        self.negation = merged["negation"]
        if self.negation not in NEGATIONS:
            raise ProfileError(f"{source}: negation must be one of {list(NEGATIONS)}")
        self.negation_domains, self.negation_targets = [], []
        for domain in merged["negation_domains"]:
            terms = _strings(domain["terms"], "negation_domains.terms")
            target = negation.targets(terms)
            self.negation_targets.append((domain["prefix"], target))
            pattern = target if self.negation == "extended" else negation_pattern(terms)
            self.negation_domains.append((domain["prefix"], pattern))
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
                "exceptions": _cwd_exceptions(h.get("exceptions", []), source),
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
        raw = path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{path}: {exc}") from None
    profile = Profile(data, str(path))
    profile.digest = hashlib.sha256(raw).hexdigest()  # of the bytes in use, for receipts
    return profile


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
