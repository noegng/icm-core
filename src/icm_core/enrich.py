"""Offline metadata compiler: ``icm-core enrich`` writes ``icm.compiled.json``.

The artifact is versioned, sorted and diffable. For each public section it stores
suggested ``tags``, anti-collision ``weak`` words, implicit ``intents`` (symptom
phrasings that feed intent matching) and suggested ``eval_cases``. Each entry
carries the SHA-256 of the section content it was computed from: a later edit
makes the entry stale, the index ignores it and ``doctor`` reports it.

Nothing here runs at routing time. Providers:

* ``heuristic`` (default): local, deterministic, standard library only;
* ``command``: an external program chosen by the user (for instance an LLM
  wrapper). It receives one JSON object on stdin and must print one JSON
  object. Nothing is sent anywhere unless the user names that program.

Hand-written front matter always wins (see ``library.scan``). Private sections
are skipped unless ``include_private`` is set.
"""

import json
import math
import os
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from .library import MAX_INTENT, MAX_INTENTS, content_digest, phrase, scan, valid_intents
from .engine import protected_words
from .lifecycle import retired
from .text import STOP, WEAK, words

VERSION = 1
MAX_TAGS = 8
MAX_CASES = 5
ENTRY_KEYS = {"source_digest", "tags", "weak", "intents", "distilled", "eval_cases"}


class CompiledError(ValueError):
    pass


# -- artifact -----------------------------------------------------------------

def _word_list(value, limit):
    return (isinstance(value, list) and len(value) <= limit
            and all(isinstance(v, str) and 0 < len(v) <= 40 and words(v) for v in value))


def check_entry(key, entry):
    """Raise CompiledError when an entry is malformed. Used for files and providers."""
    if not isinstance(entry, dict) or set(entry) - ENTRY_KEYS:
        raise CompiledError(f"{key}: entry accepts {sorted(ENTRY_KEYS)}")
    if not isinstance(entry.get("source_digest", ""), str):
        raise CompiledError(f"{key}: source_digest must be a string")
    for name in ("tags", "weak"):
        if not _word_list(entry.get(name, []), MAX_TAGS):
            raise CompiledError(f"{key}: {name} must list at most {MAX_TAGS} short words")
    for name in ("intents", "distilled"):
        if not valid_intents(entry.get(name, []), words):
            raise CompiledError(f"{key}: {name} must list at most {MAX_INTENTS} one-line phrases "
                                f"of {MAX_INTENT} characters")
    cases = entry.get("eval_cases", [])
    if not (isinstance(cases, list) and len(cases) <= MAX_CASES and all(
            isinstance(c, dict) and set(c) == {"query", "expect"} and isinstance(c["query"], str)
            and 0 < len(c["query"]) <= MAX_INTENT and isinstance(c["expect"], list)
            and all(isinstance(e, str) for e in c["expect"]) for c in cases)):
        raise CompiledError(f"{key}: eval_cases must list at most {MAX_CASES} {{query, expect}} objects")


def load(path):
    """Return the ``sections`` map of a compiled artifact, or {} when the file is absent."""
    path = Path(path)
    if path.is_symlink():
        raise CompiledError(f"{path}: must not be a symlink")
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CompiledError(f"{path}: invalid JSON ({exc})") from None
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("sections"), dict):
        raise CompiledError(f"{path}: expected {{\"version\": {VERSION}, \"sections\": {{...}}}}")
    for key, entry in data["sections"].items():
        check_entry(key, entry)
    return {k: _effective(v) for k, v in data["sections"].items()}


def _effective(entry):
    """Distilled intents (validated decisions) come first and survive regeneration."""
    merged = list(dict.fromkeys(entry.get("distilled", []) + entry.get("intents", [])))[:MAX_INTENTS]
    return {**entry, "intents": merged}


def dump(path, sections, generator):
    """Write the artifact atomically: sorted keys, one field per line, trailing newline."""
    path = Path(path)
    text = json.dumps({"version": VERSION, "generator": generator, "sections": sections},
                      ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".icm-compiled-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def raw(path):
    """The stored sections, distilled intents kept apart (for rewriting)."""
    path = Path(path)
    if not path.is_symlink() and not path.is_file():
        return {}
    load(path)  # validate (refuses symlinks)
    return json.loads(path.read_text(encoding="utf-8"))["sections"]


def status(root, compiled_name, rules_label="Rules", private=()):
    """Compare the artifact with the library. Returns counts and the ids concerned."""
    root = Path(root)
    entries = load(root / compiled_name)
    records, _ = scan(root, words, rules_label)
    current = {k: content_digest(r["path"], r["title"], r["heading"], r["description"], r["body"])
               for k, r in records.items()}
    public = {k for k in records if not k.startswith(private)} if private else set(records)
    stale = sorted(k for k, e in entries.items() if k in current and e.get("source_digest") != current[k])
    orphans = sorted(k for k in entries if k not in current)
    missing = sorted(k for k in public if k not in entries and not retired(records[k]))
    return {"present": (root / compiled_name).is_file(), "entries": len(entries),
            "stale": stale, "orphans": orphans, "missing": missing}


# -- providers ----------------------------------------------------------------

class Heuristic:
    """Deterministic, local suggestions from the library itself (no model, no network)."""

    name = "heuristic-1"

    def prepare(self, sections):
        self.n = max(1, len(sections))
        self.df = Counter(w for s in sections.values() for w in words(s["body"]))
        self.label_folders = {}
        for s in sections.values():
            folder = s["path"].rpartition("/")[0]
            for w in words(s["label"]):
                self.label_folders.setdefault(w, set()).add(folder)
        self.folders = len({s["path"].rpartition("/")[0] for s in sections.values()})

    def propose(self, section, neighbours):
        label = words(section["label"])
        body = section["body"].partition("\n")[2] if section["body"].startswith("## ") else section["body"]
        tf = Counter(re.findall(r"[a-z0-9]+", phrase(body)))
        candidates = [w for w in words(body) - label - WEAK - STOP if len(w) >= 4 and w.isalpha()]
        tags = sorted(candidates, key=lambda w: (-tf[w] * math.log(1 + self.n / (1 + self.df[w])), w))[:4]
        folder = section["path"].rpartition("/")[0]
        protected = protected_words(section)
        weak = sorted(w for w in label - WEAK - protected
                      if len(self.label_folders.get(w, ())) >= 3 and folder in self.label_folders[w]
                      and len(self.label_folders[w]) * 2 > self.folders)[:4]
        intents = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", body):
            informative = [w for w in re.findall(r"[a-z0-9]+", phrase(sentence))
                           if w in words(w) and w not in WEAK and len(w) >= 4]
            if len(informative) >= 2:
                intents.append(" ".join(dict.fromkeys(informative[:6])))
        heading = section["heading"] or section["title"]
        if tags:
            intents.append(f"{heading} {tags[0]}".casefold())
        intents = list(dict.fromkeys(i[:MAX_INTENT] for i in intents if words(i)))[:8]
        cases = [{"query": f"How should I handle {heading.casefold()}?"[:MAX_INTENT], "expect": [section["path"]]}]
        return {"tags": tags, "weak": weak, "intents": intents, "eval_cases": cases}


class Command:
    """External provider. stdin: {"section", "neighbours", "limits"}; stdout: one entry object."""

    def __init__(self, argv, timeout=60.0):
        if not argv:
            raise CompiledError("The command provider needs a program")
        self.argv, self.timeout = list(argv), timeout
        self.name = "command:" + Path(self.argv[0]).name

    def prepare(self, sections):
        pass

    def propose(self, section, neighbours):
        payload = {
            "section": {k: section[k] for k in ("path", "title", "heading", "description", "body")},
            "neighbours": neighbours,
            "limits": {"tags": MAX_TAGS, "weak": MAX_TAGS, "intents": MAX_INTENTS, "eval_cases": MAX_CASES,
                       "intent_chars": MAX_INTENT},
        }
        try:
            proc = subprocess.run(self.argv, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=self.timeout, check=False)
        except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
            raise CompiledError(f"provider failed: {type(exc).__name__}") from None
        if proc.returncode != 0:
            raise CompiledError(f"provider exited with code {proc.returncode}")
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise CompiledError("provider did not print one JSON object") from None
        if not isinstance(out, dict):
            raise CompiledError("provider did not print one JSON object")
        return {k: out[k] for k in ("tags", "weak", "intents", "eval_cases") if k in out}


def neighbours_of(key, records, limit=8):
    """Titles of sections that share a folder or a label word: context against collisions."""
    me = records[key]
    folder, label = me["path"].rpartition("/")[0], words(me["label"])
    near = [k for k, r in records.items() if r["path"] != me["path"]
            and (r["path"].rpartition("/")[0] == folder or words(r["label"]) & label)]
    near.sort(key=lambda k: (-len(words(records[k]["label"]) & label), k))
    return [{"id": k, "title": records[k]["title"], "heading": records[k]["heading"],
             "description": records[k]["description"]} for k in near[:limit]]


# -- compile ------------------------------------------------------------------

def enrich(root, provider, compiled_name, *, rules_label="Rules", private=(), include_private=False,
           rebuild=False, write=True):
    """Recompute stale or missing entries. Returns a report; writes only when ``write``."""
    root = Path(root)
    target = root / compiled_name
    stored = raw(target)
    records, _ = scan(root, words, rules_label)
    eligible = {k: r for k, r in records.items() if include_private or not (private and k.startswith(private))}
    # A retired card must not shape the metadata of the current ones. Its own entry is left as it was.
    out = {k: stored[k] for k, r in eligible.items() if retired(r) and k in stored}
    eligible = {k: r for k, r in eligible.items() if not retired(r)}
    provider.prepare(eligible)
    report = {"recomputed": [], "kept": sorted(out), "dropped": [], "failed": []}
    for key, rec in sorted(eligible.items()):
        digest = content_digest(rec["path"], rec["title"], rec["heading"], rec["description"], rec["body"])
        old = stored.get(key)
        if old and old.get("source_digest") == digest and not rebuild:
            out[key] = old
            report["kept"].append(key)
            continue
        try:
            proposal = provider.propose(rec, neighbours_of(key, eligible))
            entry = {"source_digest": digest, **proposal}
            if old and old.get("distilled"):
                entry["distilled"] = old["distilled"]
            check_entry(key, entry)
        except CompiledError as exc:
            report["failed"].append(f"{key}: {exc}")
            if old:
                out[key] = old  # keep the previous (now stale) entry rather than lose it
            continue
        out[key] = {k: v for k, v in entry.items() if v}
        out[key]["source_digest"] = digest
        report["recomputed"].append(key)
    report["dropped"] = sorted(set(stored) - set(out))
    if write:
        dump(target, out, provider.name)
    report["path"] = str(target)
    return report


def distill(root, compiled_name, key, text, *, rules_label="Rules", private=()):
    """Record a validated routing decision as an intent of ``key`` (kept across enrich runs)."""
    root = Path(root)
    records, _ = scan(root, words, rules_label)
    if key not in records or (private and key.startswith(private)):
        raise CompiledError(f"Unknown public section: {key}")
    text = " ".join(text.split())
    if not valid_intents([text], words):
        raise CompiledError(f"Intent must be one line of at most {MAX_INTENT} characters with a content word")
    stored = raw(root / compiled_name)
    rec = records[key]
    entry = dict(stored.get(key) or {})
    digest = content_digest(rec["path"], rec["title"], rec["heading"], rec["description"], rec["body"])
    if entry.get("source_digest") != digest:
        # Never relabel stale suggestions as fresh: keep only validated decisions.
        entry = {"distilled": entry.get("distilled", [])}
    entry["source_digest"] = digest
    distilled = list(dict.fromkeys(entry.get("distilled", []) + [text]))
    if len(distilled) > MAX_INTENTS:
        raise CompiledError(f"{key}: at most {MAX_INTENTS} distilled intents")
    entry["distilled"] = distilled
    check_entry(key, entry)
    stored[key] = entry
    generator = "distill"
    path = root / compiled_name
    if path.is_file():
        generator = json.loads(path.read_text(encoding="utf-8")).get("generator", generator)
    dump(path, stored, generator)
    return entry
