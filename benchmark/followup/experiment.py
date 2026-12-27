"""Fictional libraries and experimental interventions. No gold labels enter route()."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from icm_core import store
from icm_core.backends import estimate
from icm_core.engine import Router, strip_negations
from icm_core.library import phrase
from icm_core.profile import Profile
from icm_core.text import SPLIT, WEAK, words

VERBS = {"write", "add", "use"}
ARMS = ("0", "R", "W", "B", "RW", "RB", "WB", "RWB")
BUDGET = 2000


def make_library(folder, book):
    """Materialize real Markdown with one section per file, plus a private prefix."""
    root = "# Handbook\n\n" + book["root"]
    (folder / "CONTEXT.md").write_text(root + "\n", encoding="utf-8")
    config = {"private": ["reserved/"]}
    if "negation" in book:
        config["negation_domains"] = [{"prefix": "rules/", "terms": [book["negation"]]}]
        key, pattern = book["ambiguous"]
        config["ambiguous"] = [{"prefix": f"rules/{key}.md", "pattern": rf"\b{pattern}\b"}]
    for name in ("rules", "reserved"):
        branch = folder / name
        branch.mkdir()
        (branch / "CONTEXT.md").write_text(f"# {name}\n", encoding="utf-8")
    for key, (title, body) in book["cards"].items():
        target = folder / ("reserved" if key == "private" else "rules") / f"{key}.md"
        meta = ""
        if key == "manual":
            alias = "/" + title.split()[0].lower()
            meta = f"---\ntriggers: [{json.dumps(alias)}]\n---\n"
        if key == book.get("trigger", [None])[0]:
            meta = f"---\ntriggers: [{json.dumps(book['trigger'][1])}]\n---\n"
        target.write_text(f"{meta}# {title}\n\n{body}\n", encoding="utf-8")
    return config, "### CONTEXT.md\n" + root


@contextmanager
def library(book):
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        base = Path(tmp)
        config, root = make_library(base, book)
        store.refresh(base, db, None, "lexical", write_catalogs=False)
        yield db, config, root


def pairs(text, labels=()):
    tokens = phrase(text).split()
    useful = (words(text) - WEAK).difference(labels)
    return {(a, b) for a, b in zip(tokens, tokens[1:])
            if a != b and min(len(a), len(b)) >= 4 and a in useful and b in useful}


class Candidate:
    """Compare small interventions around a real lexical Router."""

    def __init__(self, db, config, root, arm):
        self.arm = arm
        self.root = root
        self.router = router = Router(db, profile=Profile(config))
        if "W" in arm:
            for weak in router.weak.values():
                weak.update(VERBS)
        if "B" in arm:
            self.signals = {
                k: pairs(d["body"].partition("\n")[2], router.labels[k])
                for k, d in router.docs.items()
                if not k.startswith(router.profile.private)
                and not (d["triggers"] or d["command"] or d["required_for"])
            }

    def body_hit(self, query):
        if len(list(filter(str.strip, SPLIT.split(query)))) != 1:
            return None
        profile = self.router.profile
        hits = pairs(query)
        candidates = [
            k for k, evidence in self.signals.items()
            if hits & evidence
            and not any(k.startswith(prefix) and pattern.search(phrase(query))
                        for prefix, pattern in profile.ambiguous)
        ]
        return candidates[0] if len(candidates) == 1 else None

    def route(self, query, budget=BUDGET):
        router = self.router
        result = router.route(query, budget, estimate, exclude=router.profile.private)
        if "B" not in self.arm and "R" not in self.arm:
            return result
        if (result["contexte"] or result["hors_budget"] or not query.strip()
                or query.lstrip().startswith("/")
                or router.msg["private_note"] in result["incertain"]
                or any(strip_negations(p, router.profile.negation_domains)[1] for p in SPLIT.split(query))
                or re.sub(r"[^a-zà-ÿ]+", " ", query.casefold()).strip() in router.profile.continuations):
            return result
        if "B" in self.arm and (key := self.body_hit(query)):
            doc = router.docs[key]
            blocks = [f"### {path}\n{rules}" for path, rules in doc["parents"]]
            blocks.append(f"### {doc['path']} · {doc['title']}\n{doc['body']}")
            text = "\n\n".join(blocks)
            if estimate(text) > budget:
                result["hors_budget"].append(key)
                return result
            result.update(contexte=text, tokens=estimate(text),
                          selection=[{"id": key, "sections": [key], "body_only": True}])
            if query not in result["incertain"]:
                result["incertain"].append(query)
            return result
        if "R" in self.arm:
            if estimate(self.root) <= budget:
                result.update(contexte=self.root, tokens=estimate(self.root))
            else:
                result["hors_budget"].append("CONTEXT.md")
        return result
