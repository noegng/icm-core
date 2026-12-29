"""Who depends on whom inside a library, read from the files. Nothing is inferred.

Edges go from the dependent to what it relies on:

* ``parent rules``: a card and the ``CONTEXT.md`` of every folder above it;
* ``depends_on``, ``superseded_by``, ``supersedes``: declared in front matter;
* ``link``: a Markdown link to another file of the library;
* ``profile``: ``icm.toml`` naming a card (pins and supplements).

``impact`` answers "what should I check if I edit this file?" and also lists what
is out of reach, so that an empty answer can be told from a check that did not run.
"""

import re
from collections import namedtuple
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from . import enrich
from .frontmatter import split
from .library import scan
from .lifecycle import is_private, parse
from .profile import PROFILE_NAME
from .text import words

Edge = namedtuple("Edge", "source target kind line")
LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*)?\)")
DECLARED = ("depends_on", "superseded_by", "supersedes")


class Library:
    """Cards, folder rules and edges. ``texts`` maps each path to its raw file."""

    def __init__(self, session):
        self.root, self.profile = Path(session.library), session.profile
        self.records, self.catalogs = scan(self.root, words, self.profile.messages["rules_label"], session.compiled())
        self.cards = {}
        for key, rec in self.records.items():
            self.cards.setdefault(rec["path"], []).append(key)
        self.contexts = sorted((p.parent / "CONTEXT.md").relative_to(self.root).as_posix() for p in self.catalogs)
        self.texts = {p: (self.root / p).read_text(encoding="utf-8").replace("\r\n", "\n")
                      for p in [*self.contexts, *sorted(self.cards)]}
        self.declared = {p: parse(split(t, p)[0]) for p, t in self.texts.items()}
        self.edges = sorted(set(self._edges()))

    def private(self, path):
        return is_private(path, self.profile.private)

    def lifecycle(self, path):
        """Effective lifecycle of a card, folders included."""
        return self.records[self.cards[path][0]].get("lifecycle", {})

    def lines(self, path):
        """(line number, text) outside front matter and fenced code."""
        fence, header = "", self.texts[path].startswith("---\n")
        for number, line in enumerate(self.texts[path].splitlines(), 1):
            if header:
                header = number == 1 or line != "---"
            elif fence:
                fence = "" if line.strip().startswith(fence) else fence
            elif line.startswith(("```", "~~~")):
                fence = line[:3]
            else:
                yield number, line

    def _edges(self):
        for path in self.cards:
            for context, _ in self.records[self.cards[path][0]]["parents"]:
                yield Edge(path, context, "parent rules", 0)
        for path, life in self.declared.items():
            for kind in DECLARED:
                value = life.get(kind, [])
                for target in [value] if isinstance(value, str) else value:
                    yield Edge(path, target.partition("#")[0], kind, 0)
            for number, line in self.lines(path):
                for target in LINK.findall(re.sub(r"`[^`]*`", "", line)):
                    if (resolved := self._resolve(path, target)) is not None:
                        yield Edge(path, resolved, "link", number)
        for pin in self.profile.scoped_pins:
            yield Edge(PROFILE_NAME, pin["pin"].partition("#")[0], "profile", 0)
        for key, _ in self.profile.supplements:
            yield Edge(PROFILE_NAME, key.partition("#")[0], "profile", 0)

    def _resolve(self, path, target):
        """Library-relative target of a link, or None for a URL, an anchor or a file outside."""
        target = unquote(target.partition("#")[0])
        if not target or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|/", target):
            return None
        parts = []
        for part in (PurePosixPath(path).parent / target).parts:
            if part == "..":
                if not parts:
                    return None
                parts.pop()
            else:
                parts.append(part)
        return "/".join(parts)

    def exists(self, path):
        inside = not path.startswith("/") and ".." not in PurePosixPath(path).parts
        return path in self.texts or (inside and (self.root / path).exists())


def impact(session, target, include_private=False):
    lib = Library(session)
    target = PurePosixPath(target).as_posix().partition("#")[0]
    known = [*lib.cards, *lib.contexts]
    if target not in known or (lib.private(target) and not include_private):
        raise ValueError(f"Unknown card or CONTEXT.md: {target}")
    seen, queue = {}, [target]
    while queue:
        current = queue.pop(0)
        for edge in lib.edges:
            if edge.target != current or edge.source in seen or edge.source == target:
                continue
            # A declared dependency carries on; a link or a shared parent only reaches its own file.
            if current != target and edge.kind != "depends_on":
                continue
            # What lies behind a private card is still affected, but the way there is not named.
            way = current if include_private or not lib.private(current) else "a private card"
            seen[edge.source] = edge.kind if current == target else f"{edge.kind} (through {way})"
            queue.append(edge.source)
    relies = sorted({(e.target, e.kind) for e in lib.edges if e.source == target})
    shown = {p for p in [*known, PROFILE_NAME] if include_private or not lib.private(p)}
    chain = [p.as_posix() for p in PurePosixPath(target).parents]
    doc = lib.records[lib.cards[target][0]] if target in lib.cards else {}
    holds = {k: doc[k] for k in ("command", "required_for") if doc.get(k)}
    compiled = sorted(k for k in enrich.load(lib.root / lib.profile.compiled) if k.partition("#")[0] == target)
    return {
        "target": target,
        "affected": [{"path": p, "why": seen[p]} for p in sorted(seen) if p in shown],
        "affected_private": sum(p not in shown for p in seen),
        "relies_on": [{"path": p, "why": k} for p, k in relies if p in shown or (p not in known and not lib.private(p))],
        "rebuild": [*(("" if c == "." else c + "/") + "INDEX.md" for c in chain), *compiled],
        "holds": holds,
        "not_affected": sorted(shown - set(seen) - {target, PROFILE_NAME}),
    }


def show(report):
    rows = [f"{report['target']}"]
    for title, items in (("Affected", report["affected"]), ("Relies on", report["relies_on"])):
        rows.append(f"{title}: {len(items) or 'none'}")
        rows += [f"  {i['path']}  ({i['why']})" for i in items]
    if report["affected_private"]:
        rows.append(f"  + {report['affected_private']} private card(s), named with --private")
    rows.append("Rebuild: " + ", ".join(report["rebuild"]))
    if report["holds"]:
        rows.append("Serves: " + ", ".join(f"{k} {v}" for k, v in report["holds"].items()))
    rows.append(f"Checked and not affected: {len(report['not_affected'])}")
    return "\n".join(rows) + "\n"
