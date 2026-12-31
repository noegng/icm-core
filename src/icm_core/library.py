"""Read an ICM library: folders with CONTEXT.md rules and Markdown cards.

Layout rules:

* every folder that is visited needs a non-empty ``CONTEXT.md``;
* names starting with ``.`` or ``_``, symlinks, ``README.md``, ``AGENTS.md``
  and ``INDEX.md`` are never cards;
* a card is split into sections at level-two headings (``## ``);
* ``INDEX.md`` catalogues are generated, and a hand-written ``INDEX.md``
  without the generator marker is protected.
"""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote

from . import lifecycle
from .frontmatter import split
from .text import fold

MARK = "<!-- icm:catalogue-v1 -->"
RESERVED_FILES = {"CONTEXT.md", "INDEX.md", "AGENTS.md", "README.md"}
RESERVED_COMMANDS = {"/help", "/quit"}
MAX_INTENT = 200
MAX_INTENTS = 20


def phrase(text):
    """Normalised phrase with surrounding spaces, for whole-word matching."""
    return " " + " ".join(re.findall(r"[a-z0-9]+", fold(text))) + " "


def parse(path, words):
    """Parse a card. ``words`` is the tokenizer used to validate ``weak``."""
    meta, raw = split(path.read_text(encoding="utf-8"), str(path))
    if not isinstance(meta, dict):
        raise TypeError(f"{path}: invalid metadata")
    title = re.search(r"^# (.+)$", raw, re.MULTILINE)
    name = title[1] if title else path.stem
    desc = meta.get("description", name)
    tags = meta.get("tags", [])
    if not isinstance(desc, str) or not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError(f"{path}: invalid description or tags")
    triggers = meta.get("triggers", [])
    if not isinstance(triggers, list) or not all(isinstance(t, str) and phrase(t).strip() for t in triggers):
        raise ValueError(f"{path}: invalid triggers")
    command = meta.get("command")
    if command is not None and not isinstance(command, str):
        raise ValueError(f"{path}: invalid command")
    required = meta.get("required_for", [])
    if not isinstance(required, list) or not all(isinstance(t, str) and phrase(t).strip() for t in required):
        raise ValueError(f"{path}: invalid required_for")
    weak = meta.get("weak", [])
    if not isinstance(weak, list) or not all(isinstance(t, str) and words(t) for t in weak):
        raise ValueError(f"{path}: invalid weak")
    intents = meta.get("intents", [])
    if not valid_intents(intents, words):
        raise ValueError(f"{path}: invalid intents (at most {MAX_INTENTS} one-line phrases of "
                         f"{MAX_INTENT} characters, each with a content word)")
    return {
        "title": name,
        "description": desc,
        "tags": tags,
        "body": raw.strip(),
        "triggers": triggers,
        "command": command,
        "required_for": required,
        "weak": weak,
        "intents": intents,
        "lifecycle": lifecycle.parse(meta),
    }


def valid_intents(intents, words):
    return (isinstance(intents, list) and len(intents) <= MAX_INTENTS
            and all(isinstance(t, str) and words(t) and len(t) <= MAX_INTENT and "\n" not in t for t in intents))


def content_digest(path, title, heading, description, body):
    """Digest of what a section says, independent of metadata and backend (for icm.compiled.json)."""
    data = json.dumps([path, title, heading, description, body], ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def sections(body):
    lines, heading, fence = [], "", ""
    for line in body.splitlines():
        if fence:
            if line.strip().startswith(fence):
                fence = ""
        elif line.startswith(("```", "~~~")):
            fence = line[:3]
        elif line.startswith("## "):
            if any(s.strip() and not s.startswith("# ") for s in lines):
                yield heading, "\n".join(lines).strip()
            heading, lines = line[3:], []
        lines.append(line)
    if lines:
        yield heading, "\n".join(lines).strip()


def command_index(docs, view=None):
    """Map ``/command`` aliases to section ids. Manual-only cards are returned apart.

    A retired card keeps its alias only while no other card claims it. Other cards may
    share one only if their validity windows never meet; the one in force on the
    date of ``view`` then answers, else the most recent.
    """
    view = view or lifecycle.View()

    def life(doc):
        return doc.get("lifecycle", {})

    commands, manual, holders = {}, set(), {}
    order = sorted(docs.items(), key=lambda item: life(item[1]).get("valid_from", ""), reverse=True)
    for key, doc in sorted(order, key=lambda item: (lifecycle.retired(item[1]), not view.in_window(life(item[1])))):
        aliases = doc.get("triggers", [])
        explicit = doc.get("command")
        if explicit is not None:
            if not explicit.startswith("/") or any(t.startswith("/") for t in aliases):
                raise ValueError(f"Invalid command in {doc['path']}")
            aliases = [explicit]
        for alias in aliases:
            if not alias.startswith("/"):
                continue
            if not re.fullmatch(r"/[a-z0-9][a-z0-9_-]*", alias) or not all(t.startswith("/") for t in aliases):
                raise ValueError(f"Invalid command triggers in {doc['path']}")
            if alias in RESERVED_COMMANDS:
                raise ValueError(f"Reserved command: {alias}")
            if explicit is None:
                manual.add(key)  # even without its alias, it never answers natural language
            commands.setdefault(alias, key)
            if not lifecycle.retired(doc):
                rivals = holders.setdefault(alias, {})
                if any(path != doc["path"] and lifecycle.overlap(other, life(doc)) for path, other in rivals.items()):
                    raise ValueError(f"Ambiguous command: {alias}. Retire one card, or give them dates that do not overlap")
                rivals[doc["path"]] = life(doc)
    return commands, manual


def scan(root, words, rules_label="Rules", compiled=None, *, check_catalogs=True):
    """Return (records, catalogs) for the library rooted at ``root``.

    ``compiled`` maps section ids to ``icm.compiled.json`` entries; stale ones are ignored. Hand-written
    front matter always wins: compiled tags, weak words or intents only fill a card
    whose author left that field empty. Keys are added only when non-empty, so the
    digest of a card without intents, lifecycle or compiled metadata is unchanged.
    """
    root = Path(root)
    records, catalogs = {}, {}
    compiled = compiled or {}

    def visit(folder, parents, scopes, inherited):
        context = folder / "CONTEXT.md"
        if context.is_symlink() or not context.is_file():
            raise ValueError(f"CONTEXT.md required in {folder}")
        ctx = parse(context, words)
        if ctx["required_for"]:
            scopes = {**scopes, context.relative_to(root).as_posix(): ctx["required_for"]}
        if not ctx["body"]:
            raise ValueError(f"{context} is empty")
        chain = parents + [(context.relative_to(root).as_posix(), ctx["body"])]
        inherited = lifecycle.inherit(inherited, ctx["lifecycle"])
        links = [MARK, f"# {ctx['title']}", "", ctx["description"], "", f"[{rules_label}](CONTEXT.md)", ""]
        for p in sorted(folder.iterdir()):
            if p.name.startswith((".", "_")) or p.is_symlink():
                continue
            if p.is_dir():
                name, summary, life = visit(p, chain, scopes, inherited)
                url = quote(p.name) + "/INDEX.md"
            elif p.suffix == ".md" and p.name not in RESERVED_FILES:
                card = parse(p, words)
                name, summary = card["title"], card["description"]
                url = quote(p.name)
                life = lifecycle.inherit(inherited, card["lifecycle"])
                if not card["body"]:
                    raise ValueError(f"{p} is empty")
                path = p.relative_to(root).as_posix()
                for i, (heading, content) in enumerate(sections(card["body"])):
                    key = f"{path}#{i}"
                    extra = compiled.get(key) or {}
                    if extra and extra.get("source_digest") != content_digest(path, name, heading, summary, content):
                        extra = {}  # stale: the section changed since `icm-core enrich`
                    tags = card["tags"] or extra.get("tags", [])
                    record = {
                        "path": path,
                        "title": name,
                        "heading": heading,
                        "label": " ".join([name, heading, summary, *tags]),
                        "body": content,
                        "triggers": card["triggers"],
                        "command": card["command"],
                        "description": summary,
                        "parents": chain,
                        "scopes": scopes,
                        "required_for": card["required_for"] if i == 0 else [],
                        "weak": card["weak"] or extra.get("weak", []),
                    }
                    # Card intents (front matter) select the whole card, like triggers;
                    # compiled intents select their own section.
                    if card["intents"]:
                        if i == 0:
                            record["intents"], record["intent_scope"] = card["intents"], "card"
                    elif extra.get("intents"):
                        record["intents"], record["intent_scope"] = extra["intents"], "section"
                    if extra:
                        record["compiled"] = True
                    if life:
                        record["lifecycle"] = life
                    records[key] = record
            else:
                continue
            mark = f" ({life['status']})" if life.get("status") in lifecycle.RETIRED else ""
            links.append(f"- [{name}]({url}) — {summary}{mark}")
        out = folder / "INDEX.md"
        if check_catalogs and (out.is_symlink() or
                               (out.exists() and not out.read_text(encoding="utf-8").startswith(MARK))):
            raise ValueError(f"Hand-written index protected: {out}")
        catalogs[out] = "\n".join(links) + "\n"
        return ctx["title"], ctx["description"], inherited

    visit(root, [], {}, {})
    command_index(records)
    return records, catalogs
