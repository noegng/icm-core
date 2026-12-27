"""Read an ICM library: folders with CONTEXT.md rules and Markdown cards.

Layout rules:

* every folder that is visited needs a non-empty ``CONTEXT.md``;
* names starting with ``.`` or ``_``, symlinks, ``README.md``, ``AGENTS.md``
  and ``INDEX.md`` are never cards;
* a card is split into sections at level-two headings (``## ``);
* ``INDEX.md`` catalogues are generated, and a hand-written ``INDEX.md``
  without the generator marker is protected.
"""

import re
import unicodedata
from pathlib import Path
from urllib.parse import quote

from .frontmatter import split

MARK = "<!-- icm:catalogue-v1 -->"
RESERVED_FILES = {"CONTEXT.md", "INDEX.md", "AGENTS.md", "README.md"}
RESERVED_COMMANDS = {"/help", "/quit"}


def fold(text):
    """Lowercase and strip accents."""
    return "".join(
        c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c)
    )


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
    return {
        "title": name,
        "description": desc,
        "tags": tags,
        "body": raw.strip(),
        "triggers": triggers,
        "command": command,
        "required_for": required,
        "weak": weak,
    }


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


def command_index(docs):
    """Map ``/command`` aliases to section ids. Manual-only cards are returned apart."""
    commands, manual = {}, set()
    for key, doc in docs.items():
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
            target = commands.setdefault(alias, key)
            if docs[target]["path"] != doc["path"]:
                raise ValueError(f"Ambiguous command: {alias}")
            if explicit is None:
                manual.add(key)
    return commands, manual


def scan(root, words, rules_label="Rules"):
    """Return (records, catalogs) for the library rooted at ``root``."""
    root = Path(root)
    records, catalogs = {}, {}

    def visit(folder, parents, scopes):
        context = folder / "CONTEXT.md"
        if context.is_symlink() or not context.is_file():
            raise ValueError(f"CONTEXT.md required in {folder}")
        ctx = parse(context, words)
        if ctx["required_for"]:
            scopes = {**scopes, context.relative_to(root).as_posix(): ctx["required_for"]}
        if not ctx["body"]:
            raise ValueError(f"{context} is empty")
        chain = parents + [(context.relative_to(root).as_posix(), ctx["body"])]
        links = [MARK, f"# {ctx['title']}", "", ctx["description"], "", f"[{rules_label}](CONTEXT.md)", ""]
        for p in sorted(folder.iterdir()):
            if p.name.startswith((".", "_")) or p.is_symlink():
                continue
            if p.is_dir():
                name, summary = visit(p, chain, scopes)
                url = quote(p.name) + "/INDEX.md"
            elif p.suffix == ".md" and p.name not in RESERVED_FILES:
                card = parse(p, words)
                name, summary = card["title"], card["description"]
                url = quote(p.name)
                if not card["body"]:
                    raise ValueError(f"{p} is empty")
                for i, (heading, content) in enumerate(sections(card["body"])):
                    path = p.relative_to(root).as_posix()
                    records[f"{path}#{i}"] = {
                        "path": path,
                        "title": name,
                        "heading": heading,
                        "label": " ".join([name, heading, summary, *card["tags"]]),
                        "body": content,
                        "triggers": card["triggers"],
                        "command": card["command"],
                        "description": summary,
                        "parents": chain,
                        "scopes": scopes,
                        "required_for": card["required_for"] if i == 0 else [],
                        "weak": card["weak"],
                    }
            else:
                continue
            links.append(f"- [{name}]({url}) — {summary}")
        out = folder / "INDEX.md"
        if out.is_symlink() or (out.exists() and not out.read_text(encoding="utf-8").startswith(MARK)):
            raise ValueError(f"Hand-written index protected: {out}")
        catalogs[out] = "\n".join(links) + "\n"
        return ctx["title"], ctx["description"]

    visit(root, [], {})
    command_index(records)
    return records, catalogs
