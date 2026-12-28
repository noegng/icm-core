#!/usr/bin/env python3
"""Implicit-intent benchmark: single-use freeze, measurement and replay. 'verify' never writes.

Usage: study.py dev | detail | freeze | measure | verify
The E5 arms need the e5 extra and the pinned model (ICM_MODEL_DIR or the default cache).
"""

import argparse
import csv
import hashlib
import json
import math
import platform
import re
import sqlite3
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path.insert(0, str(SRC))

from icm_core import backends, enrich, store
from icm_core.backends import estimate
from icm_core.engine import Router
from icm_core.profile import Profile
from icm_core.text import words

BUDGET = 2000
STRATA = ("implicit", "direct", "unrelated", "near", "missing")
POSITIVE = ("implicit", "direct")
SIZES = {"implicit": 16, "direct": 8, "unrelated": 8, "near": 8, "missing": 6}
# arm: (backend, options). Baselines: "0" for lexical arms, "E0" for E5 arms.
ARMS = {
    "0": ("lexical", {}),
    "I": ("lexical", {"intents": True}),
    "H": ("lexical", {"heuristic": True}),
    "A": ("lexical", {"auto_weak": True}),
    "IA": ("lexical", {"intents": True, "auto_weak": True}),
    "M": ("lexical", {"hints": True}),
    "E0": ("e5", {}),
    "EI": ("e5", {"intents": True}),
    "EIn": ("e5", {"intents": True, "no_anchors": True}),
    "EH": ("e5", {"heuristic": True}),
    "EM": ("e5", {"hints": True}),
}
INPUTS = ("handbooks.json", "dev.tsv", "test.tsv", "PROTOCOL.md", "study.py")
FROZEN, RAW, SUMMARY = HERE / "FROZEN.json", HERE / "observations.json", HERE / "summary.json"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def norm(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_once(path, data):
    require(not path.exists(), f"{path.name} already exists")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


# -- material ---------------------------------------------------------------

def material(split):
    books = read(HERE / "handbooks.json")
    rows = list(csv.reader((HERE / f"{split}.tsv").open(encoding="utf-8"), delimiter="\t"))
    tasks = []
    for n, row in enumerate(rows, 1):
        require(len(row) == 4, f"{split}.tsv line {n}: 4 columns expected")
        book, stratum, gold, query = (c.strip() for c in row)
        require(book in books and book != "dev" or split == "dev", f"line {n}: unknown book {book}")
        require(stratum in STRATA, f"line {n}: unknown stratum {stratum}")
        require((stratum in POSITIVE) == bool(gold), f"line {n}: gold must be set exactly for positives")
        require(not gold or gold in books[book]["cards"], f"line {n}: unknown card {gold}")
        tasks.append({"id": f"{book}-{n:03d}", "book": book, "stratum": stratum, "query": query,
                      "gold": [f"{books[book]['cards'][gold]['folder']}/{gold}.md"] if gold else []})
    validate(books, tasks, split)
    return books, tasks


def validate(books, tasks, split):
    seen = set()
    other = "dev" if split == "test" else "test"
    others = set()
    if (HERE / f"{other}.tsv").exists():
        others = {norm(r[3]) for r in csv.reader((HERE / f"{other}.tsv").open(encoding="utf-8"), delimiter="\t")}
    intents = {norm(i) for b in books.values() for c in b["cards"].values() for i in c["intents"]}
    bodies = [norm(c["body"]) for b in books.values() for c in b["cards"].values()]
    for t in tasks:
        q = norm(t["query"])
        require(q and q not in seen, f"{t['id']}: duplicate or empty request")
        require(q not in others, f"{t['id']}: overlaps the {other} split")
        require(q not in intents, f"{t['id']}: verbatim copy of an intent")
        require(not any(q == b for b in bodies), f"{t['id']}: verbatim copy of a rule")
        seen.add(q)
        if t["stratum"] == "implicit":
            card = books[t["book"]]["cards"][t["gold"][0].rsplit("/", 1)[1][:-3]]
            label = words(" ".join([card["title"], *card["tags"]]))  # the router's own tokenizer
            require(not label & words(t["query"]), f"{t['id']}: implicit request uses a label word")
    if split == "test":
        for book in {t["book"] for t in tasks}:
            for stratum, size in SIZES.items():
                count = sum(t["book"] == book and t["stratum"] == stratum for t in tasks)
                require(count == size, f"{book}/{stratum}: {count} requests, {size} expected")


# -- libraries ----------------------------------------------------------------

def write_library(root, book, options):
    root.mkdir()
    (root / "CONTEXT.md").write_text(f"# Handbook\n\n{book['root']}\n", encoding="utf-8")
    for folder, rules in book["folders"].items():
        (root / folder).mkdir()
        (root / folder / "CONTEXT.md").write_text(f"# {folder.title()}\n\n{rules}\n", encoding="utf-8")
    for key, card in book["cards"].items():
        front = [f'description: "{card["title"]}."', "tags: [" + ", ".join(card["tags"]) + "]"]
        if options.get("intents"):
            front.append("intents:")
            front += [f'  - "{i}"' for i in card["intents"]]
        text = "---\n" + "\n".join(front) + f"\n---\n# {card['title']}\n\n## Rule\n\n{card['body']}\n"
        (root / card["folder"] / f"{key}.md").write_text(text, encoding="utf-8")
    profile = ["version = 1", f"budget = {BUDGET}"]
    if options.get("hints"):
        profile.append("hint_on_miss = true")
    if options.get("no_anchors"):
        profile += ["[intents]", "default_anchors = false"]
    if options.get("auto_weak"):
        profile += ["[auto_weak]", "enabled = true"]
    (root / "icm.toml").write_text("\n".join(profile) + "\n", encoding="utf-8")


class Book:
    """A temporary library and index for one handbook and one arm."""

    def __init__(self, book, arm, encoder):
        self.tmp = tempfile.TemporaryDirectory()
        backend, options = ARMS[arm]
        root = Path(self.tmp.name) / "lib"
        write_library(root, book, options)
        self.profile = Profile(tomllib.loads((root / "icm.toml").read_text(encoding="utf-8")))
        if options.get("heuristic"):
            enrich.enrich(root, enrich.Heuristic(), self.profile.compiled)
        encode = encoder if backend == "e5" else None
        self.db = store.connect(Path(self.tmp.name) / "state" / "index.sqlite")
        store.refresh(root, self.db, encode, backend, write_catalogs=False,
                      compiled=enrich.load(root / self.profile.compiled), anchors=self.profile.anchors)
        self.router = Router(self.db, encode, self.profile)

    def close(self):
        self.db.close()
        self.tmp.cleanup()


def observe(result):
    return {
        "cards": sorted({item["id"].split("#")[0] for item in result["selection"]}),
        "via": sorted({item.get("via", "rank") for item in result["selection"]}),
        "uncertain": len(result["incertain"]),
        "tokens": result["tokens"],
        "context": digest(result["contexte"].encode()),
        "menu": [s["id"].split("#")[0] for s in result.get("suggestions", [])],
        "menu_tokens": result.get("suggestions_tokens", 0),
    }


def run(books, tasks, arms):
    encoder = backends.E5() if any(ARMS[a][0] == "e5" for a in arms) else None
    results = {a: {} for a in arms}
    for arm in arms:
        for name in sorted({t["book"] for t in tasks}):
            book = Book(books[name], arm, encoder)
            try:
                for t in tasks:
                    if t["book"] == name:
                        result = book.router.route(t["query"], BUDGET, estimate, exclude=())
                        results[arm][t["id"]] = observe(result)
            finally:
                book.close()
    return results


# -- scoring ------------------------------------------------------------------

def sign_p(wins, losses):
    n = wins + losses
    return 1.0 if n == 0 else sum(math.comb(n, k) for k in range(wins, n + 1)) / 2 ** n


def summarize(tasks, results):
    out = {"arms": {}, "decisions": {}}
    for arm, rows in results.items():
        stats = {}
        for stratum in STRATA:
            subset = [t for t in tasks if t["stratum"] == stratum]
            got = [set(rows[t["id"]]["cards"]) for t in subset]
            stats[stratum] = {
                "n": len(subset),
                "found": sum(bool(set(t["gold"]) & g) for t, g in zip(subset, got)),
                "exact": sum(set(t["gold"]) == g for t, g in zip(subset, got)),
                "with_cards": sum(bool(g) for g in got),
            }
            if ARMS[arm][1].get("hints"):
                misses = [t for t, g in zip(subset, got) if t["gold"] and not set(t["gold"]) & g]
                stats[stratum]["menu_gold_on_misses"] = sum(bool(set(t["gold"]) & set(rows[t["id"]]["menu"]))
                                                            for t in misses)
                stats[stratum]["misses"] = len(misses)
                stats[stratum]["menus"] = sum(bool(rows[t["id"]]["menu"]) for t in subset)
        stats["tokens"] = sum(r["tokens"] for r in rows.values())
        stats["intent_selections"] = sum("intent" in r["via"] for r in rows.values())
        out["arms"][arm] = stats
        base = "0" if ARMS[arm][0] == "lexical" else "E0"
        if arm == base:
            continue
        ref = results[base]
        wins, losses, violations, extra = [], [], [], []
        for t in tasks:
            a, b = set(rows[t["id"]]["cards"]), set(ref[t["id"]]["cards"])
            if t["gold"]:
                hit, was = bool(set(t["gold"]) & a), bool(set(t["gold"]) & b)
                if hit and not was:
                    wins.append(t["id"])
                if was and not hit:
                    losses.append(t["id"])
                if (a - set(t["gold"])) - b:
                    extra.append(t["id"])
            elif a and not b:
                violations.append(t["id"])
        p = sign_p(len(wins), len(losses))
        out["decisions"][arm] = {
            "baseline": base, "wins": wins, "losses": losses, "negative_violations": violations,
            "new_wrong_cards_on_positives": extra, "p_one_sided": round(p, 6),
            "eligible": not losses and not violations and not extra and bool(wins) and p < 0.05,
        }
    return out


# -- commands -----------------------------------------------------------------

def hashes():
    return {f: digest((HERE / f).read_bytes()) for f in INPUTS}


def sources():
    return {p.name: digest(p.read_bytes()) for p in sorted((SRC / "icm_core").glob("*.py"))}


def verify(books, tasks, frozen):
    data = read(RAW)
    require(data["freeze"] == digest(FROZEN.read_bytes()), "unlinked observations")
    require(datetime.fromisoformat(data["created"]) > datetime.fromisoformat(frozen["created"])
            and data["source"] == frozen["source"], "provenance mismatch")
    require(set(data["results"]) == set(ARMS), "conditions missing")
    replay = run(books, tasks, list(ARMS))
    for arm, rows in data["results"].items():
        require(set(rows) == set(replay[arm]), f"incomplete arm {arm}")
        for key, row in rows.items():
            require(row == replay[arm][key], f"replay differs at {key}/{arm}")
    require(summarize(tasks, data["results"]) == read(SUMMARY), "summary differs from raw data")
    print(f"Implicit OK ({len(tasks)} tasks × {len(ARMS)} arms, all contexts replayed)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["dev", "detail", "freeze", "measure", "verify"])
    cmd = parser.parse_args().command
    split = "dev" if cmd in ("dev", "detail") else "test"
    books, tasks = material(split)
    if cmd == "dev":
        print(json.dumps(summarize(tasks, run(books, tasks, list(ARMS))), indent=1))
    elif cmd == "detail":
        results = run(books, tasks, list(ARMS))
        for t in tasks:
            print(t["stratum"][:4], t["gold"][:1], t["query"])
            for arm in ARMS:
                r = results[arm][t["id"]]
                print(f"    {arm:4} {r['cards']} {r['via']} menu={r['menu']}")
    elif cmd == "freeze":
        require(not RAW.exists() and not SUMMARY.exists(), "results already exist")
        write_once(FROZEN, {"created": now(), "files": hashes(), "source": sources(),
                            "model": backends.E5_REVISION})
        print("Frozen", digest(FROZEN.read_bytes()))
    else:
        frozen = read(FROZEN)
        require(frozen["files"] == hashes(), "frozen inputs changed")
        if cmd == "verify":
            verify(books, tasks, frozen)
            return
        require(not RAW.exists() and not SUMMARY.exists(), "results already exist")
        require(sources() == frozen["source"], "engine changed since freeze")
        start = now()
        results = run(books, tasks, list(ARMS))
        write_once(RAW, {"created": start, "freeze": digest(FROZEN.read_bytes()), "source": sources(),
                         "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                         "system": platform.system(), "machine": platform.machine(), "results": results})
        write_once(SUMMARY, summarize(tasks, results))
        verify(books, tasks, frozen)


if __name__ == "__main__":
    main()
