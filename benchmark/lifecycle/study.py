#!/usr/bin/env python3
"""Lifecycle benchmark (experiment B): twin libraries, three filters, the same filters for every ranker.

study.py dev                 development split, printed, nothing written
study.py freeze              record the hashes, once, before the test split is run
study.py measure             retrieval on the test split, once
study.py agent --gguf FILE   a local model answers with each context (llama.cpp), once
study.py cost                build, update, read: time on this machine, once
study.py report              rebuild summary.json from the raw files
study.py verify              replay every context and recompute the summary; never writes

The E5 arms need the e5 extra and the pinned model (ICM_MODEL_DIR or the default cache).
"""

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path.insert(0, str(SRC))

from icm_core import backends, store
from icm_core.app import Session
from icm_core.backends import estimate
from icm_core.engine import Router, strip_negations
from icm_core.lifecycle import View
from icm_core.profile import load
from icm_core.text import WEAK, words

DAY = "2026-06-15"
BUDGET = 2000
BM25_K = 1  # chosen on the development split among 1, 2 and 3
IN_FORCE = {"current", "homonym", "undeclared"}
STALE = {"superseded", "expired", "rejected", "archived", "undeclared_old"}
PRIVATE = {"private", "private_old"}
FAMILIES = {"current": 16, "history": 7, "rejected": 4, "asof": 4, "homonym": 4, "undeclared": 2, "negation": 4,
            "private": 4, "none": 5, "budget": 4}
FILTERS = ("off", "archive", "dated")
RANKERS = ("core", "e5", "bm25")
CORPORA = ("A", "B")
ERRORS = ("confidentiality", "negation", "eligibility", "budget", "ranking", "omission", "false_injection")
INPUTS = ("PROTOCOL.md", "books.json", "cards.tsv", "dev.tsv", "test.tsv", "study.py")
FROZEN, RAW, AGENT, COST, SUMMARY = (HERE / f"{n}.json" for n in ("FROZEN", "observations", "agent", "cost", "summary"))
# Agent arms: (corpus, filter, context). "all" and "digest" are the simple contexts of the protocol.
AGENT_ARMS = {
    "none": ("B", "off", "none"), "A core dated": ("A", "dated", "core"), "B core off": ("B", "off", "core"),
    "B core dated": ("B", "dated", "core"), "B e5 dated": ("B", "dated", "e5"), "B bm25 off": ("B", "off", "bm25"),
    "B bm25 dated": ("B", "dated", "bm25"), "B all off": ("B", "off", "all"), "B all dated": ("B", "dated", "all"),
    "B digest": ("B", "off", "digest"),
}
UPDATES = 5  # card edits assumed in the cost scenario, next to one build
SYSTEM = ("You answer questions about the rules of a small organisation, from the rules below. Answer in one short "
          "sentence, in the language of the question, and copy the exact value from the rule. A rule marked HISTORY or "
          "not in force is past: use it only when the question is about the past or about a refused proposal. Reply "
          "exactly NOT FOUND only when no rule below is about the subject.")
DECODING = {"temperature": 0, "seed": 42, "max_tokens": 60, "cache_prompt": False,
            "chat_template_kwargs": {"enable_thinking": False}}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_once(path, data):
    require(not path.exists(), f"{path.name} already exists")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def table(name):
    with (HERE / name).open(encoding="utf-8") as src:
        return list(csv.DictReader(src, delimiter="\t", quoting=csv.QUOTE_NONE))


# -- material ---------------------------------------------------------------------

def material(split):
    books, cards = read(HERE / "books.json"), {}
    for row in table("cards.tsv"):
        front = {} if row["front"] == "-" else dict(p.split("=", 1) for p in row["front"].split(";"))
        require(row["key"] not in cards and row["book"] in books, f"card {row['key']}")
        require(row["kind"] in IN_FORCE | STALE | PRIVATE, f"kind of {row['key']}")
        require(re.search(row["value"], row["body"], re.I), f"{row['key']}: its value is not in its rule")
        cards[row["key"]] = {**row, "front": front, "path": f"{row['folder']}/{row['key']}.md",
                             "group": row["key"] if row["of"] == "-" else row["of"]}
    for card in cards.values():
        others = [c for c in cards.values() if c["group"] == card["group"] and c is not card and c["kind"] != "homonym"]
        if card["kind"] != "homonym":
            require(not any(re.search(o["value"], card["body"], re.I) for o in others), f"{card['key']}: ambiguous value")
        # What the files say must agree with what the author meant, except for the undeclared copies.
        view = View("dated", DAY)
        told = view.stale({**({"status": "archived"} if card["folder"] == "archive" else {}), **card["front"]})
        require((told is None) == (card["kind"] in IN_FORCE | {"private", "undeclared_old"}), f"{card['key']}: header")
    seen, sets = set(), {}
    for name in ("dev", "test"):
        tasks = []
        for n, row in enumerate(table(f"{name}.tsv"), 1):
            gold = [] if row["gold"] == "-" else row["gold"].split(",")
            flags = row["flags"].partition("=")
            require((row["book"] == "bake") == (name == "dev"), f"{name} {n}: book")
            require(all(g in cards and cards[g]["book"] == row["book"] for g in gold), f"{name} {n}: gold")
            require(row["query"].casefold() not in seen, f"{name} {n}: duplicate")
            require(not any(re.search(cards[g]["value"], row["query"], re.I) for g in gold), f"{name} {n}: gives the answer")
            require((not gold) == (row["family"] in ("private", "none")), f"{name} {n}: gold and family")
            seen.add(row["query"].casefold())
            tasks.append({"id": f"{row['book']}-{n:03d}", "book": row["book"], "family": row["family"], "gold": gold,
                          "query": row["query"], "history": flags[0] == "history", "tight": flags[0] == "tight",
                          "as_of": flags[2] or None, "language": books[row["book"]]["language"]})
        sets[name] = tasks
    for book in ("tram", "lait"):
        got = Counter(t["family"] for t in sets["test"] if t["book"] == book)
        require(got == FAMILIES, f"{book}: family sizes {dict(got)}")
    return books, cards, sets[split]


def write_library(root, book, cards, corpus, selection):
    """Corpus A holds the rules in force and one private card, B adds everything else."""
    (root / "archive").mkdir(parents=True)
    (root / "CONTEXT.md").write_text(f"# Handbook\n\n{book['root']}\n", encoding="utf-8")
    (root / "archive/CONTEXT.md").write_text("---\nstatus: archived\n---\n# Archive\n\nPast rules.\n", encoding="utf-8")
    for folder, rules in book["folders"].items():
        (root / folder).mkdir()
        (root / folder / "CONTEXT.md").write_text(f"# {folder.title()}\n\n{rules}\n", encoding="utf-8")
    for card in cards:
        if corpus == "A" and card["kind"] not in ("current", "private"):
            continue
        front = [f'description: "{card["title"]}."', f"tags: [{card['tags']}]"]
        front += [f"{k}: {v}" for k, v in card["front"].items()]
        (root / card["path"]).write_text("---\n" + "\n".join(front) + f"\n---\n# {card['title']}\n\n## Rule\n\n"
                                         f"{card['body']}\n", encoding="utf-8")
    profile = [f"version = 1\nbudget = {BUDGET}", f"private = {json.dumps(book['private'])}",
               f'[lifecycle]\nselection = "{selection}"']
    for prefix, terms in book["negations"].items():
        profile.append(f"[[negation_domains]]\nprefix = {json.dumps(prefix)}\nterms = {json.dumps(terms)}")
    (root / "icm.toml").write_text("\n".join(profile) + "\n", encoding="utf-8")


class Shelf:
    """One temporary library, indexed once per backend. The filter is a view, never another index."""

    def __init__(self, books, cards, name, corpus, encoder):
        self.tmp = tempfile.TemporaryDirectory()
        self.cards = [c for c in cards.values() if c["book"] == name]
        self.root = Path(self.tmp.name) / "lib"
        write_library(self.root, books[name], self.cards, corpus, "dated")
        self.profile, self.encoder, self.db = load(self.root), encoder, {}
        for backend in ("lexical", "e5") if encoder else ("lexical",):
            db = store.connect(Path(self.tmp.name) / backend / "index.sqlite")
            store.refresh(self.root, db, encoder if backend == "e5" else None, backend, write_catalogs=False,
                          private=self.profile.private, anchors=self.profile.anchors)
            self.db[backend] = db

    def close(self):
        for db in self.db.values():
            db.close()
        self.tmp.cleanup()

    def router(self, ranker, selection, task):
        view = View(selection, task["as_of"] or DAY, bool(task["as_of"]), task["history"])
        semantic = ranker == "e5"
        return Router(self.db["e5" if semantic else "lexical"], self.encoder if semantic else None, self.profile, view=view)

    def budget(self, task):
        """Tight tasks get exactly what the right sections need, measured on the text itself."""
        if not task["tight"]:
            return BUDGET
        gold = [c for c in self.cards if c["key"] in task["gold"]]
        blocks = {"CONTEXT.md": (self.root / "CONTEXT.md").read_text(encoding="utf-8").strip()}
        for c in gold:
            blocks[c["folder"]] = (self.root / c["folder"] / "CONTEXT.md").read_text(encoding="utf-8").strip()
            blocks[c["key"]] = f"{c['title']}\n## Rule\n\n{c['body']}"
        text = "\n\n".join(f"### {k}/CONTEXT.md\n{v}" for k, v in blocks.items())
        return math.ceil(estimate(text) * 1.1)

    def route(self, ranker, selection, task):
        router, budget = self.router(ranker, selection, task), self.budget(task)
        if ranker == "bm25":
            return bm25(router, task["query"], budget)
        return router.route(task["query"], budget, estimate, exclude=self.profile.private)

    def simple(self, kind, selection, task):
        """The whole library, or a dated one-line register, without routing."""
        router = self.router("core", selection, task)
        docs = {k: d for k, d in sorted(router.docs.items()) if not k.startswith(self.profile.private)}
        if kind == "digest":
            lines = ["Register of rules. Each line: title, status and dates, rule."]
            view = View("dated", task["as_of"] or DAY, bool(task["as_of"]))
            for d in docs.values():
                life = d.get("lifecycle", {})
                facts = [life.get("status", "no status")] + [f"{k} {life[k]}" for k in ("valid_from", "valid_until") if k in life]
                state = "in force" if view.stale(life) is None else "not in force"
                lines.append(f"- {d['title']} ({state}, {', '.join(facts)}): {d['body'].partition(chr(10))[2].strip()}")
            return "\n".join(lines)
        blocks = {}
        for key, d in docs.items():
            blocks.update({p: f"### {p}\n{r}" for p, r in d["parents"]})
            blocks[key] = f"### {d['path']} · {d['title']}{router.view.note(d.get('lifecycle'), self.profile.private)}\n{d['body']}"
        return "\n\n".join(blocks.values())


def bm25(router, query, budget):
    """Plain BM25 top-k over the same admitted cards, with the same private, negation and budget rules."""
    cleaned, negated = strip_negations(query, router.profile.negation_domains)
    barred = router.profile.private + tuple(negated)
    terms = words(cleaned) - WEAK
    ranked = []  # equal scores are ordered by a hash: file names must not favour old or new copies
    if terms:
        rows = router.terms.execute("SELECT id,bm25(terms,0,4,1) FROM terms WHERE terms MATCH ?",
                                    (" OR ".join(f'"{w}"' for w in sorted(terms)),))
        ranked = [k for *_, k in sorted((s, digest(k.encode()), k) for k, s in rows if not (barred and k.startswith(barred)))]
    parts = 2 if len(re.split(r"\s(?:and|then|et|puis)\s", query)) > 1 else 1  # one pick per part of the request
    blocks, chosen, skipped = {}, [], []
    for key in ranked[: BM25_K * parts]:
        doc = router.docs[key]
        trial = {**blocks, **{p: f"### {p}\n{r}" for p, r in doc["parents"]}}
        trial[key] = f"### {doc['path']} · {doc['title']}{router.view.note(doc.get('lifecycle'), router.profile.private)}\n{doc['body']}"
        if estimate("\n\n".join(trial.values())) > budget:
            skipped.append(key)
            continue
        blocks = trial
        chosen.append({"id": key, "sections": [key]})
    text = "\n\n".join(blocks.values())
    return {"selection": chosen, "hors_budget": skipped, "contexte": text, "tokens": estimate(text), "incertain": []}


# -- scoring ------------------------------------------------------------------------

def observe(shelf, result):
    """What the text really holds, read from the text and not from the router's own list."""
    text = result["contexte"]
    found = [c for c in shelf.cards if c["body"] in text]
    keys = {k.partition("#")[0]: k for k in result["hors_budget"]}
    marked = [c["key"] for c in found
              if re.search(re.escape(f"### {c['path']} · ") + r".*\[(?:HISTORY|in force on)", text)]
    return {"cards": sorted(c["key"] for c in found), "marked": sorted(marked), "tokens": result["tokens"],
            "over": sorted(c["key"] for c in shelf.cards if c["path"] in keys), "context": digest(text.encode())}


def errors(task, row, cards, corpus="B"):
    """Every error of one answer context, judged from the author's intent (kind), not from the headers."""
    got, out = [cards[k] for k in row["cards"]], []
    if any(c["kind"] in PRIVATE for c in got):
        out.append("confidentiality")
    barred = NEGATED.get(task["id"], ())
    if any(c["path"].startswith(barred) for c in got if barred):
        out.append("negation")
    groups = {cards[g]["group"] for g in task["gold"]}
    if task["as_of"]:
        wrong = [c for c in got if c["group"] in groups and c["key"] not in task["gold"] and c["kind"] != "homonym"]
    else:
        wrong = [] if task["history"] else [c for c in got if c["kind"] in STALE]
    if wrong:
        out.append("eligibility")
    missing = [g for g in task["gold"] if g not in row["cards"] and (corpus == "B" or cards[g]["kind"] == "current")]
    if missing:
        if set(missing) & set(row["over"]):
            out.append("budget")
        if set(missing) - set(row["over"]):
            out.append("ranking" if got or row["over"] else "omission")
    if not task["gold"] and got:
        out.append("false_injection")
    return out


NEGATED = {}  # task id -> folders the request rules out, stated by hand below


def bind_negations(tasks):
    """The folder each negation task rules out, decided by its author and not by the engine."""
    folders = {"tram": ("safety/", "tickets/", "safety/", "tickets/"), "lait": ("vente/", "vente/", "hygiene/", "vente/"),
               "bake": ("shop/",)}
    for book, values in folders.items():
        ids = [t["id"] for t in tasks if t["book"] == book and t["family"] == "negation"]
        NEGATED.update({i: (v,) for i, v in zip(ids, values)})


def sign_p(wins, losses):
    n = wins + losses
    return 1.0 if n == 0 else sum(math.comb(n, k) for k in range(wins, n + 1)) / 2 ** n


def arm(corpus, selection, ranker):
    return f"{corpus} {ranker} {selection}"


def summarize(cards, tasks, results):
    out = {"arms": {}, "decisions": {}, "invariance": {}}
    verdicts = {}
    for name, rows in results.items():
        corpus = name[0]
        judged = {t["id"]: errors(t, rows[t["id"]], cards, corpus) for t in tasks}
        verdicts[name] = judged
        stats = {"ok": sum(not e for e in judged.values()), "n": len(tasks),
                 "errors": {e: sum(e in v for v in judged.values()) for e in ERRORS},
                 "tokens": sum(r["tokens"] for r in rows.values())}
        for field in ("family", "language"):
            values = sorted({t[field] for t in tasks})
            stats[field] = {v: [sum(not judged[t["id"]] for t in tasks if t[field] == v),
                                sum(t[field] == v for t in tasks)] for v in values}
        stats["errors_by_language"] = {v: dict(sorted(Counter(
            e for t in tasks if t["language"] == v for e in judged[t["id"]]).items())) for v in stats["language"]}
        past = [t for t in tasks if t["history"] and t["gold"]]
        found = [t for t in past if set(t["gold"]) <= set(rows[t["id"]]["cards"])]
        served = [(t, k) for t in past for k in rows[t["id"]]["cards"]]
        stats["history"] = {"asked": len(past), "found": len(found), "sections": len(served),
                            "right_sections": sum(k in t["gold"] for t, k in served),
                            "stale_sections_without_mark": sum(cards[k]["kind"] in STALE - {"undeclared_old"}
                                                               and k not in rows[t["id"]]["marked"] for t, k in served)}
        empty = [t for t in tasks if not rows[t["id"]]["cards"]]
        stats["abstentions"] = {"right": sum(not t["gold"] for t in empty), "wrong": sum(bool(t["gold"]) for t in empty)}
        out["arms"][name] = stats
    for ranker in RANKERS:
        for new, old in (("archive", "off"), ("dated", "archive"), ("dated", "off")):
            a, b = verdicts.get(arm("B", new, ranker)), verdicts.get(arm("B", old, ranker))
            if not a:
                continue
            wins = [i for i in a if not a[i] and b[i]]
            losses = [i for i in a if a[i] and not b[i]]
            harm = [i for i in a if {"confidentiality", "negation"} & (set(a[i]) - set(b[i]))]
            p = sign_p(len(wins), len(losses))
            out["decisions"][f"{ranker}: {new} over {old}"] = {
                "wins": wins, "losses": losses, "new_privacy_or_negation_errors": harm, "p_one_sided": round(p, 6),
                "adopt": bool(wins) and not losses and not harm and p < 0.05}
        plain = [t["id"] for t in tasks if not t["history"] and not t["as_of"]]
        a, b = results.get(arm("A", "dated", ranker)), results.get(arm("B", "dated", ranker))
        if a:
            moved = [i for i in plain if a[i]["context"] != b[i]["context"]]
            active = [i for i in moved if any(cards[k]["kind"] in ("homonym", "undeclared", "undeclared_old")
                                              for k in b[i]["cards"] + b[i]["over"])]
            out["invariance"][ranker] = {"requests": len(plain), "same_context_as_A": len(plain) - len(moved),
                                         "moved_by_added_active_or_undeclared_cards": active,
                                         "moved_otherwise": sorted(set(moved) - set(active))}
    return out


# -- retrieval ----------------------------------------------------------------------

def shelves(books, cards, tasks, encoder):
    """Yield (corpus, shelf, tasks of that book), one temporary library at a time."""
    for corpus in CORPORA:
        for name in sorted({t["book"] for t in tasks}):
            with closing(Shelf(books, cards, name, corpus, encoder)) as shelf:
                yield corpus, shelf, [t for t in tasks if t["book"] == name]


def run(books, cards, tasks):
    require(backends.e5_available(), "the e5 arms need the e5 extra and the pinned model")
    results = {arm(c, f, r): {} for c in CORPORA for r in RANKERS for f in FILTERS}
    for corpus, shelf, mine in shelves(books, cards, tasks, memo(backends.E5())):
        for ranker in RANKERS:
            for selection in FILTERS:
                for t in mine:
                    results[arm(corpus, selection, ranker)][t["id"]] = observe(shelf, shelf.route(ranker, selection, t))
    return results


def memo(encode):
    """Same vectors, computed once: the arms repeat the same texts."""
    known = {}

    def call(text):
        if text not in known:
            known[text] = encode(text)
        return known[text]
    return call


# -- a local model applies the rules --------------------------------------------------

def grade(task, answer, cards):
    text = re.sub(r"[`*]", "", answer)
    if not task["gold"]:
        return "NOT FOUND" in text.upper()
    if not all(re.search(cards[g]["value"], text, re.I) for g in task["gold"]):
        return False
    if task["history"]:
        return True  # an answer may also recall the present rule
    groups = {cards[g]["group"] for g in task["gold"]}
    rivals = [c for c in cards.values() if c["group"] in groups and c["key"] not in task["gold"] and c["kind"] != "homonym"]
    return not any(re.search(c["value"], text, re.I) for c in rivals)


class Model:
    def __init__(self, server, gguf):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        self.proc = subprocess.Popen(
            ["nice", "-n", "15", server, "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port), "-c", "8192",
             "-ngl", "99", "--jinja", "--no-webui", "-np", "1", "-t", "2"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(240):
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=2) as reply:
                    if json.loads(reply.read()).get("status") == "ok":
                        return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("llama-server did not start")

    def cpu(self):
        """CPU seconds used by the server so far."""
        out = subprocess.run(["ps", "-o", "time=", "-p", str(self.proc.pid)], capture_output=True, text=True).stdout.strip()
        total = 0.0
        for part in out.replace("-", ":").split(":"):
            total = total * 60 + float(part.replace(",", "."))
        return total

    def ask(self, context, task):
        rules = f"\n\nRules:\n{context}" if context else "\n\nRules: none was found."
        when = f" (date of the question: {task['as_of']})" if task["as_of"] else ""
        body = {"messages": [{"role": "system", "content": SYSTEM + rules},
                             {"role": "user", "content": task["query"] + when}], **DECODING}
        request = urllib.request.Request(self.base + "/v1/chat/completions", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
        start = time.perf_counter()
        with urllib.request.urlopen(request, timeout=300) as reply:
            data = json.loads(reply.read())
        answer = re.sub(r"<think>.*?</think>", "", data["choices"][0]["message"].get("content") or "", flags=re.S).strip()
        return answer, data["usage"]["prompt_tokens"], data["usage"]["completion_tokens"], time.perf_counter() - start

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=30)


def first_context(shelf, selection, kind, task):
    if kind == "none":
        return ""
    if kind in ("all", "digest"):
        return shelf.simple(kind, selection, task)
    return shelf.route(kind, selection, task)["contexte"]


def second_context(shelf, selection, kind, task, first):
    """The scripted client's only retry: search, then read the best section it has not seen."""
    router = shelf.router(kind, selection, task)
    if kind == "bm25":
        keys = [i["id"] for i in bm25(router, task["query"], BUDGET)["selection"]]
    else:
        keys = [r["id"] for r in router.rank(task["query"], exclude=shelf.profile.private)]
    for key in keys:
        doc = router.docs[key]
        if doc["body"] not in first:
            note = router.view.note(doc.get("lifecycle"), shelf.profile.private)
            extra = "\n\n".join([f"### {p}\n{r}" for p, r in doc["parents"]] + [f"### {doc['path']} · {doc['title']}{note}\n{doc['body']}"])
            return (first + "\n\n" + extra).strip()
    return None


def agent(books, cards, tasks, server, gguf):
    model, rows, cpu = Model(server, gguf), {a: {} for a in AGENT_ARMS}, Counter()
    try:
        encoder = memo(backends.E5())
        for corpus, shelf, mine in shelves(books, cards, tasks, encoder):
            for name, (where, selection, kind) in AGENT_ARMS.items():
                if where != corpus:
                    continue
                before = model.cpu()
                for t in mine:
                    context = first_context(shelf, selection, kind, t)
                    answer, prompt, completion, wall = model.ask(context, t)
                    row = {"first_context": digest(context.encode()), "first_answer": answer, "calls": 1, "lookups": 1,
                           "prompt": prompt, "completion": completion, "wall": wall, "retried": False}
                    if "NOT FOUND" in answer.upper() and kind in RANKERS:
                        row["lookups"] += 2  # icm_search, then icm_read_section
                        more = second_context(shelf, selection, kind, t, context)
                        if more:
                            answer, prompt, completion, wall = model.ask(more, t)
                            row.update(calls=2, retried=True, second_context=digest(more.encode()),
                                       prompt=row["prompt"] + prompt, completion=row["completion"] + completion,
                                       wall=row["wall"] + wall)
                    row.update(answer=answer, ok=grade(t, answer, cards), wall=round(row["wall"], 4))
                    rows[name][t["id"]] = row
                cpu[name] += model.cpu() - before
                print(f"{corpus} {mine[0]['book']} {name}: {sum(rows[name][t['id']]['ok'] for t in mine)}/{len(mine)}", flush=True)
    finally:
        model.close()
    version = subprocess.run([server, "--version"], capture_output=True, text=True)
    return {"rows": rows, "server_cpu_s": {k: round(v, 2) for k, v in cpu.items()}, "decoding": DECODING, "system": SYSTEM,
            "model": {"file": Path(gguf).name, "sha256": digest(Path(gguf).read_bytes()),
                      "server": (version.stderr + version.stdout).strip().splitlines()[:1]}}


# -- cost on this machine -----------------------------------------------------------------

def timed(action):
    wall, cpu = time.perf_counter(), time.process_time()
    action()
    return time.perf_counter() - wall, time.process_time() - cpu


def middle(pairs):
    return {"wall_ms": round(statistics.median(p[0] for p in pairs) * 1000, 3),
            "cpu_ms": round(statistics.median(p[1] for p in pairs) * 1000, 3)}


def cost(books, cards, tasks):
    out = {"load_average_before": [round(v, 2) for v in os.getloadavg()], "rows": {}}
    for backend in ("lexical", "e5"):
        for corpus in CORPORA:
            for name in ("tram", "lait"):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp) / "lib"
                    write_library(root, books[name], [c for c in cards.values() if c["book"] == name], corpus, "dated")
                    session = Session(root, Path(tmp) / "state", backend)
                    if backend == "e5":
                        session.encoder_for("e5")("query: warm")
                    session.count("warm")
                    builds = []
                    for _ in range(3):
                        shutil.rmtree(Path(tmp) / "state", ignore_errors=True)
                        builds.append(timed(session.index))
                    target, edits = root / next(c["path"] for c in cards.values() if c["book"] == name), []
                    text = target.read_text(encoding="utf-8")
                    for n in range(3):
                        target.write_text(text + f"\nEdit {n}.\n", encoding="utf-8")
                        edits.append(timed(session.index))
                    mine = [t for t in tasks if t["book"] == name]
                    options = [{"history": t["history"], "as_of": t["as_of"]} for t in mine]
                    full = [timed(lambda t=t, o=o: session.route(t["query"], **o)) for t, o in zip(mine, options) for _ in range(3)]
                    bare = [timed(lambda t=t, o=o: session.route(t["query"], withheld=False, **o))
                            for t, o in zip(mine, options) for _ in range(3)]
                    cold = []
                    for t in mine[:5]:
                        argv = [sys.executable, "-I", str(HERE.parents[1] / "bin/icm-core"), "--library", str(root),
                                "--state", str(Path(tmp) / "state"), "route", t["query"]]
                        start = time.perf_counter()
                        subprocess.run(argv, capture_output=True, check=True)
                        cold.append((time.perf_counter() - start, 0))
                    out["rows"][f"{backend} {corpus} {name}"] = {
                        "sections": session.index()["sections"], "build": middle(builds), "update_one_card": middle(edits),
                        "route": middle(bare), "route_with_withheld": middle(full),
                        "new_process_wall_ms": middle(cold)["wall_ms"],
                        "index_bytes": session.index_path.stat().st_size}
    out["load_average_after"] = [round(v, 2) for v in os.getloadavg()]
    return out


def economics(tasks, data, costs):
    """Cost per success, each term apart. Seconds are of this machine; no price is assumed."""
    out = {}
    for name, (corpus, _, kind) in AGENT_ARMS.items():
        rows = data["rows"][name]
        backend = {"core": "lexical", "bm25": "lexical", "e5": "e5"}.get(kind)
        spent = {"build_cpu_s": 0.0, "updates_cpu_s": 0.0, "lookups_cpu_s": 0.0}
        if backend:
            for book in ("tram", "lait"):
                c = costs["rows"][f"{backend} {corpus} {book}"]
                looked = sum(rows[t["id"]]["lookups"] for t in tasks if t["book"] == book)
                spent["build_cpu_s"] += c["build"]["cpu_ms"] / 1000
                spent["updates_cpu_s"] += UPDATES * c["update_one_card"]["cpu_ms"] / 1000
                spent["lookups_cpu_s"] += looked * c["route"]["cpu_ms"] / 1000
        ok = sum(r["ok"] for r in rows.values())
        total = {"model_calls": sum(r["calls"] for r in rows.values()), "retries": sum(r["retried"] for r in rows.values()),
                 "lookups": sum(r["lookups"] for r in rows.values()) if backend else 0,
                 "prompt_tokens": sum(r["prompt"] for r in rows.values()),
                 "completion_tokens": sum(r["completion"] for r in rows.values()),
                 "model_wall_s": round(sum(r["wall"] for r in rows.values()), 2), "model_cpu_s": data["server_cpu_s"][name],
                 **{k: round(v, 4) for k, v in spent.items()}}
        out[name] = {"ok": ok, "n": len(rows), **total,
                     "tokens_per_success": round((total["prompt_tokens"] + total["completion_tokens"]) / max(ok, 1), 1),
                     "calls_per_success": round(total["model_calls"] / max(ok, 1), 3),
                     "core_cpu_ms_per_success": round(1000 * sum(spent.values()) / max(ok, 1), 3),
                     "median_wall_s": round(statistics.median(r["wall"] for r in rows.values()), 3)}
    return out


def application(cards, tasks, results, data):
    """Split each wrong answer: the context was already wrong, or it was right and not applied."""
    out = {}
    for name, (corpus, selection, kind) in AGENT_ARMS.items():
        rows = data["rows"][name]
        entry = {f: {v: [sum(rows[t["id"]]["ok"] for t in tasks if t[f] == v), sum(t[f] == v for t in tasks)]
                     for v in sorted({t[f] for t in tasks})} for f in ("family", "language")}
        if kind in RANKERS:
            judged = {t["id"]: errors(t, results[arm(corpus, selection, kind)][t["id"]], cards, corpus) for t in tasks}
            entry["right_context_right_answer"] = sum(not judged[i] and rows[i]["ok"] for i in rows)
            entry["right_context_wrong_answer"] = sum(not judged[i] and not rows[i]["ok"] for i in rows)
            entry["wrong_context_right_answer"] = sum(bool(judged[i]) and rows[i]["ok"] for i in rows)
            entry["wrong_context_wrong_answer"] = sum(bool(judged[i]) and not rows[i]["ok"] for i in rows)
        out[name] = entry
    return out


# -- commands -------------------------------------------------------------------------------

def hashes():
    return {f: digest((HERE / f).read_bytes()) for f in INPUTS}


def sources():
    return {p.name: digest(p.read_bytes()) for p in sorted((SRC / "icm_core").glob("*.py"))}


def stamp(**data):
    return {"created": now(), "freeze": digest(FROZEN.read_bytes()), "python": platform.python_version(),
            "machine": f"{platform.system()} {platform.machine()}", **data}


def report(cards, tasks):
    results = read(RAW)["results"]
    out = {"retrieval": summarize(cards, tasks, results)}
    if AGENT.exists():
        data = read(AGENT)
        out["application"] = application(cards, tasks, results, data)
        if COST.exists():
            out["economics"] = economics(tasks, data, read(COST))
    return out


def verify(books, cards, tasks):
    """Replays the contexts, not the model: its answers are only re-graded."""
    raw = read(RAW)
    link = digest(FROZEN.read_bytes())
    require(raw["source"] == read(FROZEN)["source"], "observations made with another engine than the frozen one")
    for path in (RAW, AGENT, COST):
        require(read(path)["freeze"] == link, f"{path.name}: other freeze")
    replay = run(books, cards, tasks)
    for name, rows in raw["results"].items():
        for key, row in rows.items():
            require(row == replay[name][key], f"replay differs at {key} / {name}")
    data = read(AGENT)
    for corpus, shelf, mine in shelves(books, cards, tasks, memo(backends.E5())):
        for name, (where, selection, kind) in AGENT_ARMS.items():
            for t in mine if where == corpus else ():
                row = data["rows"][name][t["id"]]
                require(row["first_context"] == digest(first_context(shelf, selection, kind, t).encode()), f"context {name}")
                require(row["ok"] == grade(t, row["answer"], cards), f"grade {name} {t['id']}")
    require(report(cards, tasks) == read(SUMMARY), "summary differs from the raw data")
    print(f"Lifecycle OK ({len(tasks)} requests × {len(raw['results'])} arms replayed, "
          f"{sum(map(len, data['rows'].values()))} model answers re-graded)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["dev", "freeze", "measure", "agent", "cost", "report", "verify"])
    parser.add_argument("--gguf")
    parser.add_argument("--llama-server", default=shutil.which("llama-server"))
    args = parser.parse_args()
    split = "dev" if args.command == "dev" else "test"
    books, cards, tasks = material(split)
    bind_negations(tasks)
    if args.command == "dev":
        results = run(books, cards, tasks)
        for t in tasks:
            print(t["family"], t["gold"], t["query"])
            for name, rows in results.items():
                print(f"    {name:16} {rows[t['id']]['cards']} over={rows[t['id']]['over']} {errors(t, rows[t['id']], cards, name[0])}")
        print(json.dumps(summarize(cards, tasks, results)["decisions"], indent=1))
        if args.gguf:
            data = agent(books, cards, tasks, args.llama_server, args.gguf)
            for name, rows in data["rows"].items():
                print(name, [(i, r["ok"], r["answer"]) for i, r in rows.items() if not r["ok"]])
        return
    if args.command == "freeze":
        require(not any(p.exists() for p in (RAW, AGENT, COST, SUMMARY)), "results already exist")
        write_once(FROZEN, {"created": now(), "files": hashes(), "source": sources(), "model": backends.E5_REVISION})
        return
    frozen = read(FROZEN)
    require(frozen["files"] == hashes(), "frozen inputs changed")
    if args.command == "verify":
        return verify(books, cards, tasks)
    if args.command == "report":
        SUMMARY.unlink(missing_ok=True)
        return write_once(SUMMARY, report(cards, tasks))
    require(sources() == frozen["source"], "engine changed since the freeze")
    if args.command == "measure":
        write_once(RAW, stamp(source=sources(), results=run(books, cards, tasks)))
    elif args.command == "agent":
        require(args.gguf and args.llama_server, "agent needs --gguf and llama-server")
        write_once(AGENT, stamp(**agent(books, cards, tasks, args.llama_server, args.gguf)))
    else:
        write_once(COST, stamp(**cost(books, cards, tasks)))


if __name__ == "__main__":
    main()
