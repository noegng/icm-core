#!/usr/bin/env python3
"""Addendum to benchmark/lifecycle and benchmark/causes: corrected scoring, fairer baselines, new cases.

study.py dev                 spent data only: BM25 variants, leaked anchors, re-scoring; writes nothing
study.py freeze              record the hashes, once, before any new request is routed
study.py measure             route the new requests, once
study.py agent --gguf FILE   a local model answers and picks (llama.cpp), once
study.py cost                time each operation apart, once
study.py report              rebuild summary.json from the raw files
study.py verify              replay the contexts, re-grade the answers, recompute the summary; never writes

The two earlier studies are imported and read, never written. Without the e5 extra and
its model, ``verify`` replays the lexical arms only and says so.
"""

import argparse
import importlib.util
import json
import math
import os
import re
import shutil
import statistics
import sys
import time
import urllib.request
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))

from icm_core import backends
from icm_core.backends import estimate
from icm_core.engine import strip_negations
from icm_core.lifecycle import View
from icm_core.profile import NEGATIVE_ANCHORS
from icm_core.text import SPLIT, WEAK, fold, words


def earlier(name):
    spec = importlib.util.spec_from_file_location(f"{name}_study", HERE.parent / name / "study.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIFE, CAUSES = earlier("lifecycle"), earlier("causes")
require, digest, now, read, write_once = LIFE.require, LIFE.digest, LIFE.now, LIFE.read, LIFE.write_once

BUDGET = 2000
# BM25 variants: how the request is cut, cards per part, and the share of the best score a card needs.
FROZEN_BM25 = ("whole", 1, 0.0)  # the baseline of benchmark/lifecycle
VARIANTS = [(cut, k, window) for cut in ("whole", "clause") for k in (1, 2, 3) for window in (0.0, 0.6, 0.8)]
CHOSEN = ("whole", 3, 0.6)  # by ``choose_variant`` on spent data, checked by ``verify``
RANKERS = {"core": None, "e5": None, "bm25 first": FROZEN_BM25, "bm25": CHOSEN}
FILTERS = ("off", "dated")
READERS = ("core", "e5", "bm25")  # rankers whose contexts a model reads, under "dated"
POLICIES = ("none", "next", "placebo")
MENUS = ("LM", "LMI", "EM", "EMI")
PENALTIES = (1, 2)  # cost of a wrong card, next to 1 for a right one; the decision uses 2
NEAR_WORDS, NEAR_MEANING = 0.5, 0.89  # nearer than this to a built-in negative anchor is a leak (set on spent data)
ROUNDS = 5
INPUTS = ("PROTOCOL.md", "study.py", "books.json", "cards.tsv", "requests.tsv", "handbooks.json", "implicit.tsv",
          "../lifecycle/study.py", "../lifecycle/cards.tsv", "../lifecycle/test.tsv", "../lifecycle/observations.json",
          "../lifecycle/agent.json", "../causes/study.py", "../causes/handbooks.json", "../causes/implicit-test.tsv",
          "../causes/negation-test.tsv", "../causes/observations.json")
FROZEN, RAW, AGENT, COST, SUMMARY = (HERE / f"{n}.json" for n in ("FROZEN", "observations", "agent", "cost", "summary"))
PICK = CAUSES.PROMPT
PICK_PLAIN = PICK.replace("; an example in parentheses shows how they may put it", "")  # a menu without phrasings
APPLY = ("You help somebody in the situation described, from the rules below. Answer in one short sentence, in the "
         "language of the request, and copy the exact value from the rule. Reply exactly NOT FOUND when no rule below "
         "covers the situation.")


# -- material ---------------------------------------------------------------------

def table(name):
    lines = (HERE / name).read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    require(all(line.count("\t") == len(head) - 1 for line in lines), f"{name}: columns")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:]]


def material():
    """The two new handbooks and their requests, held to the same checks as the first ones."""
    books, cards, tasks, seen = read(HERE / "books.json"), {}, [], set()
    for row in table("cards.tsv"):
        front = {} if row["front"] == "-" else dict(p.split("=", 1) for p in row["front"].split(";"))
        require(row["key"] not in cards and re.search(row["value"], row["body"], re.I), f"card {row['key']}")
        cards[row["key"]] = {**row, "front": front, "path": f"{row['folder']}/{row['key']}.md",
                             "group": row["key"] if row["of"] == "-" else row["of"]}
    first = Counter((c["book"], c["kind"]) for c in LIFE.material("test")[1].values())
    for book in books:
        kinds = {k: sum(c["book"] == book and c["kind"] == k for c in cards.values()) for k in LIFE.IN_FORCE | LIFE.STALE | LIFE.PRIVATE}
        require(all(first["tram", k] == n for k, n in kinds.items()), f"{book}: not the composition of the first study")
    for card in cards.values():
        rivals = [c for c in cards.values() if c["group"] == card["group"] and c is not card and c["kind"] != "homonym"]
        require(card["kind"] == "homonym" or not any(re.search(o["value"], card["body"], re.I) for o in rivals),
                f"{card['key']}: ambiguous value")
        told = View("dated", LIFE.DAY).stale({**({"status": "archived"} if card["folder"] == "archive" else {}), **card["front"]})
        require((told is None) == (card["kind"] in LIFE.IN_FORCE | {"private", "undeclared_old"}), f"{card['key']}: header")
    for n, row in enumerate(table("requests.tsv"), 1):
        gold = [] if row["gold"] == "-" else row["gold"].split(",")
        name, _, value = row["flags"].partition("=")
        require(all(cards[g]["book"] == row["book"] for g in gold) and row["query"].casefold() not in seen, f"request {n}")
        require(not any(re.search(cards[g]["value"], row["query"], re.I) for g in gold), f"request {n} gives the answer")
        require((not gold) == (row["family"] in ("private", "none")), f"request {n}: gold and family")
        require((name == "not") == (row["family"] == "negation") and (name != "not" or value.rstrip("/") in books[row["book"]]["folders"]),
                f"request {n}: negation")
        seen.add(row["query"].casefold())
        tasks.append({"id": f"{row['book']}-{n:03d}", "book": row["book"], "family": row["family"], "gold": gold,
                      "query": row["query"], "history": name == "history", "tight": name == "tight",
                      "as_of": value if name == "as_of" else None, "barred": value if name == "not" else None,
                      "language": books[row["book"]]["language"]})
    for book in books:
        require(Counter(t["family"] for t in tasks if t["book"] == book) == LIFE.FAMILIES, f"{book}: family sizes")
    return books, cards, tasks


def judge(task, row, cards):
    """Errors of the first study, with the folder ruled out taken from the task itself."""
    LIFE.NEGATED.clear()
    if task.get("barred"):
        LIFE.NEGATED[task["id"]] = (task["barred"],)
    return LIFE.errors(task, row, cards)


def implicit_material():
    books, tasks, seen = read(HERE / "handbooks.json"), [], set()
    for n, line in enumerate((HERE / "implicit.tsv").read_text(encoding="utf-8").splitlines(), 1):
        book, family, gold, query = line.split("\t")
        cards = books[book]["cards"]
        require((family in CAUSES.NEGATIVES) == (not gold) and query.casefold() not in seen, f"implicit {n}")
        require(not any(query.casefold() == i.casefold() for c in cards.values() for i in c["intents"]), f"implicit {n}: copy")
        if family == "implicit":
            require(not words(" ".join([cards[gold]["title"], *cards[gold]["tags"]])) & words(query), f"implicit {n}: label word")
        seen.add(query.casefold())
        tasks.append({"id": f"{book}-i{n:03d}", "book": book, "family": family, "query": query,
                      "gold": f"{cards[gold]['folder']}/{gold}.md" if gold else None})
    for book in books.values():
        for card in book["cards"].values():
            require(re.search(card["value"], card["body"], re.I), f"{card['title']}: value")
    return books, tasks


# -- leaked anchors -----------------------------------------------------------------

def near_copy(query, anchor):
    """Share of words two short sentences have in common, stop words included."""
    a, b = (set(re.findall(r"\w+", fold(t))) for t in (query, anchor))
    return len(a & b) / len(a | b) if a | b else 0.0


def leaks(tasks, encoder=None):
    """Requests that copy a negative anchor built into the engine: right by construction, so not evidence."""
    out = {}
    for t in tasks:
        found = [a for a in NEGATIVE_ANCHORS if near_copy(t["query"], a) >= NEAR_WORDS]
        if encoder and not found:
            q = encoder(f"query: {t['query']}")
            found = [a for a in NEGATIVE_ANCHORS if float(encoder(f"query: {a}") @ q) >= NEAR_MEANING]
        if found:
            out[t["id"]] = found[0]
    return out


# -- a fairer BM25 --------------------------------------------------------------------

def bm25_ranking(router, query, cut):
    """[(part, score, key)...] best first within each part. Same private and negation rules as Core."""
    prof, out = router.profile, []
    for number, part in enumerate([query] if cut == "whole" else [p for p in SPLIT.split(query) if p.strip()]):
        cleaned, negated = strip_negations(part.strip(), prof.negation_domains)
        barred, terms = prof.private + tuple(negated), words(cleaned) - WEAK
        if terms:
            rows = router.terms.execute("SELECT id,bm25(terms,0,4,1) FROM terms WHERE terms MATCH ?",
                                        (" OR ".join(f'"{w}"' for w in sorted(terms)),))
            out.append([(s, k) for s, _, k in sorted((s, digest(k.encode()), k) for k, s in rows
                                                     if not (barred and k.startswith(barred)))])
    return out


def bm25(router, query, budget, variant):
    cut, k, window = variant
    if cut == "whole" and len(re.split(r"\s(?:and|then|et|puis)\s", query)) > 1:
        k *= 2  # as in the first study: one pick per part
    picks = dict.fromkeys(key for part in bm25_ranking(router, query, cut)
                          for s, key in part[:k] if s <= part[0][0] * window)
    blocks, chosen, skipped = {}, [], []
    for key in picks:
        trial = {**blocks, **section(router, key)}
        if estimate("\n\n".join(trial.values())) > budget:
            skipped.append(key)
            continue
        blocks = trial
        chosen.append({"id": key, "sections": [key]})
    text = "\n\n".join(blocks.values())
    return {"selection": chosen, "hors_budget": skipped, "contexte": text, "tokens": estimate(text), "incertain": []}


def section(router, key):
    doc = router.docs[key]
    note = router.view.note(doc.get("lifecycle"), router.profile.private)
    return {**{p: f"### {p}\n{r}" for p, r in doc["parents"]}, key: f"### {doc['path']} · {doc['title']}{note}\n{doc['body']}"}


def route(shelf, ranker, selection, task):
    kind = "e5" if ranker == "e5" else "core"
    if ranker in ("core", "e5"):
        return shelf.route(kind, selection, task)
    return bm25(shelf.router(kind, selection, task), task["query"], shelf.budget(task), RANKERS[ranker])


def choose_variant(scores):
    """Fixed rule: most right contexts, then fewest tokens, then the order of VARIANTS."""
    return max(VARIANTS, key=lambda v: (scores[v][0], -scores[v][1]))


# -- retries --------------------------------------------------------------------------

def search(router, ranker, query):
    """The client's search: every admitted card in the ranker's own order, minus what the request rules out."""
    prof = router.profile
    if ranker == "bm25":
        parts = bm25_ranking(router, query, CHOSEN[0])
        depth = max(map(len, parts), default=0)
        return list(dict.fromkeys(part[n][1] for n in range(depth) for part in parts if n < len(part)))
    negated = strip_negations(query, prof.negation_domains)[1]
    return [r["id"] for r in router.rank(query, exclude=prof.private + tuple(negated))]


def retry_card(router, ranker, policy, query, first):
    """The card a retry adds. It sees the request and the first context, never the expected answer.

    ``placebo`` takes a card the ranker does not put in its first five: if it helps as much as
    ``next``, the second call helped, not the search.
    """
    if policy == "none":
        return None
    ranked = search(router, ranker, query)
    unseen = [k for k in ranked if router.docs[k]["body"] not in first]
    if policy == "next":
        return unseen[0] if unseen else None
    barred = router.profile.private + tuple(strip_negations(query, router.profile.negation_domains)[1])
    others = [k for k in router.docs if not (barred and k.startswith(barred)) and k not in ranked[:5]
              and router.docs[k]["body"] not in first]
    return min(others, key=lambda k: digest(f"{query}\n{k}".encode()), default=None)


def lookups(answer, seen_new):
    """Router calls really made: the route, a search after NOT FOUND, a read only if there was a card to read."""
    return 1 + ("NOT FOUND" in answer.upper()) * (1 + bool(seen_new))


def add(router, first, key):
    return (first + "\n\n" + "\n\n".join(section(router, key).values())).strip()


# -- runs ------------------------------------------------------------------------------

def shelves(books, cards, tasks, encoder):
    for name in sorted({t["book"] for t in tasks}):
        with closing(LIFE.Shelf(books, cards, name, "B", encoder)) as shelf:
            yield shelf, [t for t in tasks if t["book"] == name]


def run_lifecycle(books, cards, tasks, encoder):
    out = {f"{r} {f}": {} for r in RANKERS for f in FILTERS if encoder or r != "e5"}
    for shelf, mine in shelves(books, cards, tasks, encoder):
        for name, rows in out.items():
            ranker, selection = name.rsplit(" ", 1)
            for t in mine:
                rows[t["id"]] = LIFE.observe(shelf, route(shelf, ranker, selection, t))
    return out


def run_implicit(books, tasks, encoder):
    arms = {a: v for a, v in CAUSES.IMPLICIT.items() if encoder or v[0] == "lexical"}
    return CAUSES.run(books, tasks, arms, encoder)


def contexts(books, cards, tasks, encoder):
    """(ranker, task, router, first context) for every arm a model reads."""
    for shelf, mine in shelves(books, cards, tasks, encoder):
        for ranker in READERS if encoder else [r for r in READERS if r != "e5"]:
            for t in mine:
                yield ranker, t, shelf.router("e5" if ranker == "e5" else "core", "dated", t), route(shelf, ranker, "dated", t)["contexte"]


def variant_scores(cards, tasks, books):
    """Every BM25 variant on the first study's test requests, which are spent: this is development."""
    LIFE.bind_negations(tasks)
    known = dict(LIFE.NEGATED)
    out = {v: [0, 0, 0] for v in VARIANTS}
    for shelf, mine in shelves(books, cards, tasks, None):
        for t in mine:
            router, budget = shelf.router("core", "dated", t), shelf.budget(t)
            for v in VARIANTS:
                row = LIFE.observe(shelf, bm25(router, t["query"], budget, v))
                LIFE.NEGATED.update(known)
                out[v][0] += not LIFE.errors(t, row, cards)
                out[v][1] += row["tokens"]
                out[v][2] += bool(t["gold"]) and bool(set(row["cards"]) - set(t["gold"]))
    return out


# -- a local model ------------------------------------------------------------------------

def chat(model, system, user):
    body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], **LIFE.DECODING}
    request = urllib.request.Request(model.base + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    start = time.perf_counter()
    with urllib.request.urlopen(request, timeout=300) as reply:
        data = json.loads(reply.read())
    answer = re.sub(r"<think>.*?</think>", "", data["choices"][0]["message"].get("content") or "", flags=re.S).strip()
    usage = data["usage"]
    return {"answer": answer, "tokens": usage["prompt_tokens"] + usage["completion_tokens"], "wall": round(time.perf_counter() - start, 4)}


def menu_request(task, row):
    """System and user text of the choice. The prompt mentions examples only when the menu shows some."""
    lines = [f"{n}. {line.split(' — ', 1)[1]}" for n, line in enumerate(row["menu_text"].splitlines()[1:], 1)]
    return lines, f"Request: {task['query']}\n\nRules:\n" + "\n".join(lines)


def final_cards(row, answer):
    """What the client ends up with: cards the router loaded, plus the one picked, if any."""
    pick = CAUSES.picked(row, answer) if answer is not None else None
    return sorted({*row["cards"], *([pick] if pick else [])})


def apply_request(book, task, cards):
    rules = "\n\n".join(f"### {c}\n{book['cards'][Path(c).stem]['title']}\n{book['cards'][Path(c).stem]['body']}" for c in cards)
    return APPLY + f"\n\nRules:\n{rules}", task["query"]


def run_agent(life, implicit, observed, server, gguf):
    model, encoder = LIFE.Model(server, gguf), LIFE.memo(backends.E5())
    out = {"retries": {r: {p: {} for p in POLICIES} for r in READERS}, "menus": {a: {} for a in MENUS}}
    try:
        for ranker, t, router, first in contexts(*life, encoder):
            answer, prompt, completion, wall = model.ask(first, t)
            base = {"context": digest(first.encode()), "first": answer, "answer": answer, "added": None, "calls": 1,
                    "tokens": prompt + completion, "wall": round(wall, 4)}
            for policy in POLICIES:
                row = dict(base)
                if "NOT FOUND" in answer.upper() and (key := retry_card(router, ranker, policy, t["query"], first)):
                    again, prompt, completion, wall = model.ask(add(router, first, key), t)
                    row.update(answer=again, added=key, calls=2, tokens=base["tokens"] + prompt + completion,
                               wall=round(base["wall"] + wall, 4))
                out["retries"][ranker][policy][t["id"]] = row
        books, tasks = implicit
        for arm in MENUS:
            for t in tasks:
                row, step = observed[arm][t["id"]], {"pick": None, "applied": None}
                if row["menu"]:
                    lines, user = menu_request(t, row)
                    step["pick"] = chat(model, PICK if any("(" in line for line in lines) else PICK_PLAIN, user)
                cards = final_cards(row, step["pick"] and step["pick"]["answer"])
                if cards:
                    step["applied"] = chat(model, *apply_request(books[t["book"]], t, cards))
                out["menus"][arm][t["id"]] = step
            print(arm, "done", flush=True)
    finally:
        model.close()
    return {**out, "model": {"file": Path(gguf).name, "sha256": digest(Path(gguf).read_bytes())}, "decoding": LIFE.DECODING}


# -- scoring -------------------------------------------------------------------------------

def two_sided(wins, losses):
    """Exact sign test. Both directions were possible, so both tails count."""
    n, k = wins + losses, max(wins, losses)
    return 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n)


def paired(ids, a, b):
    """``a`` against ``b``: scores by request id."""
    wins, losses = [i for i in ids if a[i] > b[i]], [i for i in ids if a[i] < b[i]]
    return {"wins": len(wins), "losses": len(losses), "p_two_sided": round(two_sided(len(wins), len(losses)), 6),
            "won": wins, "lost": losses}


def score_lifecycle(cards, tasks, results):
    arms, right, ids = {}, {}, [t["id"] for t in tasks]
    for name, rows in results.items():
        judged = {t["id"]: judge(t, rows[t["id"]], cards) for t in tasks}
        extra = {t["id"]: bool(t["gold"]) and bool(set(rows[t["id"]]["cards"]) - set(t["gold"])) for t in tasks}
        right[name] = {i: not judged[i] for i in ids}
        arms[name] = {"right": sum(right[name].values()), "right_and_nothing_else": sum(right[name][i] and not extra[i] for i in ids),
                      "with_extra_cards": sum(extra.values()), "tokens": sum(r["tokens"] for r in rows.values()),
                      "errors": {e: sum(e in v for v in judged.values()) for e in LIFE.ERRORS},
                      "family": {f: [sum(right[name][t["id"]] for t in tasks if t["family"] == f), 2 * n] for f, n in LIFE.FAMILIES.items()}}
    pairs = [("core dated", "bm25 dated"), ("e5 dated", "bm25 dated"), ("e5 dated", "core dated"), ("bm25 dated", "bm25 first dated"),
             *((f"{r} dated", f"{r} off") for r in RANKERS)]
    return {"arms": arms, "pairs": {f"{a} / {b}": paired(ids, right[a], right[b]) for a, b in pairs}}


def score_retries(cards, tasks, rows):
    out, ok, ids = {}, {}, [t["id"] for t in tasks]
    for ranker, policies in rows.items():
        for policy, got in policies.items():
            name = f"{ranker} {policy}"
            ok[name] = {t["id"]: LIFE.grade(t, got[t["id"]]["answer"], cards) for t in tasks}
            asked = [t for t in tasks if "NOT FOUND" in got[t["id"]]["first"].upper()]
            tried = [t for t in tasks if got[t["id"]]["added"]]
            stem = {t["id"]: Path(got[t["id"]]["added"].partition("#")[0]).stem for t in tried}
            out[name] = {
                "right": sum(ok[name].values()), "retries": len(tried), "tokens": sum(r["tokens"] for r in got.values()),
                "lookups": sum(1 if policy == "none" else lookups(got[i]["first"], got[i]["added"]) for i in ids),
                "said_not_found": {"rightly": sum(not t["gold"] for t in asked), "wrongly": sum(bool(t["gold"]) for t in asked)},
                "retries_after_a_right_not_found": sum(not t["gold"] for t in tried),
                "retries_that_brought_the_expected_card": sum(stem[t["id"]] in t["gold"] for t in tried),
                "gained": sum(ok[name][t["id"]] and not LIFE.grade(t, got[t["id"]]["first"], cards) for t in tried),
                "gained_with_the_expected_card": sum(ok[name][t["id"]] and stem[t["id"]] in t["gold"] and not LIFE.grade(t, got[t["id"]]["first"], cards) for t in tried),
                "broken": sum(not ok[name][t["id"]] and LIFE.grade(t, got[t["id"]]["first"], cards) for t in tried)}
    pairs = [(f"{r} {a}", f"{r} {b}") for r in rows for a, b in (("next", "none"), ("next", "placebo"))]
    pairs += [(f"core {p}", f"bm25 {p}") for p in ("none", "next")]
    return {"arms": out, "pairs": {f"{a} / {b}": paired(ids, ok[a], ok[b]) for a, b in pairs}}


def utility(task, cards, penalty):
    """1 for the right card alone, -penalty as soon as a wrong one is there, 0 for nothing."""
    if any(c != task["gold"] for c in cards):
        return -penalty
    return int(bool(cards))


def score_menus(books, tasks, results, rows):
    out, value = {}, {}
    for arm, got in rows.items():
        final = {t["id"]: final_cards(results[arm][t["id"]], (got[t["id"]]["pick"] or {}).get("answer")) for t in tasks}
        wanted, others = [t for t in tasks if t["gold"]], [t for t in tasks if not t["gold"]]
        said = {t["id"]: (got[t["id"]]["applied"] or {"answer": "NOT FOUND"})["answer"] for t in tasks}

        def answered(t):
            return bool(re.search(books[t["book"]]["cards"][Path(t["gold"]).stem]["value"], said[t["id"]], re.I))
        value[arm] = {p: {t["id"]: utility(t, final[t["id"]], p) for t in tasks} for p in PENALTIES}
        out[arm] = {
            "right_card": sum(utility(t, final[t["id"]], 1) == 1 for t in wanted),
            "wrong_card": sum(utility(t, final[t["id"]], 1) < 0 for t in wanted),
            "card_on_a_negative": sum(bool(final[t["id"]]) for t in others), "positives": len(wanted), "negatives": len(others),
            "menus_on_negatives": sum(bool(results[arm][t["id"]]["menu"]) for t in others),
            "right_answer": sum(map(answered, wanted)),
            "answer_on_a_negative": sum("NOT FOUND" not in said[t["id"]].upper() for t in others),
            "menu_tokens": sum(results[arm][t["id"]]["menu_tokens"] for t in tasks),
            "model_tokens": sum((s or {"tokens": 0})["tokens"] for g in got.values() for s in g.values()),
            "utility": {str(p): sum(value[arm][p].values()) for p in PENALTIES}}
    pairs = {}
    for new, old in (("EMI", "EM"), ("LMI", "LM")):
        for p in PENALTIES:
            a, b = value[new][p], value[old][p]
            gain = {g: statistics.mean(a[t["id"]] - b[t["id"]] for t in tasks if bool(t["gold"]) == g) for g in (True, False)}
            row = paired([t["id"] for t in tasks], a, b)
            # Share of requests no card answers above which the phrasings cost more than they bring.
            row["break_even_share_of_negatives"] = round(gain[True] / (gain[True] - gain[False]), 3) if gain[True] > 0 > gain[False] else None
            row["worth_it"] = sum(a.values()) > sum(b.values()) and row["p_two_sided"] < 0.05
            pairs[f"{new} / {old}, wrong card costs {p}"] = row
    return {"arms": out, "pairs": pairs}


# -- the first studies, scored again ----------------------------------------------------------

def again(encoder):
    """Corrections computed from the raw files of the two studies. Post hoc: they explain, they prove nothing new."""
    books, cards, tasks = LIFE.material("test")
    LIFE.bind_negations(tasks)
    raw, agent = read(LIFE.RAW)["results"], read(LIFE.AGENT)["rows"]
    in_a = [t for t in tasks if all(cards[g]["kind"] == "current" for g in t["gold"])]
    beyond = [t for t in tasks if t not in in_a]
    out = {"library_a": {}, "clients": {}}
    for name, rows in raw.items():
        if name.startswith("A "):
            out["library_a"][name] = {
                "answerable": len(in_a), "right": sum(not LIFE.errors(t, rows[t["id"]], cards, "A") for t in in_a),
                "not_answerable": len(beyond), "served_something_anyway": sum(bool(rows[t["id"]]["cards"]) for t in beyond)}
    for name, (corpus, selection, kind) in LIFE.AGENT_ARMS.items():
        rows = agent[name]
        if kind not in LIFE.RANKERS:
            continue
        held = raw[LIFE.arm(corpus, selection, kind)]
        tried = [t for t in tasks if rows[t["id"]]["retried"]]
        gained = [t for t in tried if rows[t["id"]]["ok"] and not LIFE.grade(t, rows[t["id"]]["first_answer"], cards)]
        out["clients"][name] = {
            "lookups_reported": sum(r["lookups"] for r in rows.values()),
            "lookups_made": sum(lookups(r["first_answer"], r["retried"]) for r in rows.values()),
            "retries": len(tried), "retries_after_a_right_not_found": sum(not t["gold"] for t in tried),
            "retries_with_the_expected_card_already_there": sum(bool(t["gold"]) and set(t["gold"]) <= set(held[t["id"]]["cards"]) for t in tried),
            "gained": len(gained),
            "gained_with_the_expected_card_already_there": sum(bool(t["gold"]) and set(t["gold"]) <= set(held[t["id"]]["cards"]) for t in gained)}
        if corpus == "A":
            out["clients"][name]["right_on_answerable"] = [sum(rows[t["id"]]["ok"] for t in in_a), len(in_a)]
    scores = variant_scores(cards, tasks, books)
    out["bm25_variants"] = {f"{c} k={k} window={w}": dict(zip(("right", "tokens", "with_extra_cards"), scores[c, k, w])) for c, k, w in VARIANTS}
    out["bm25_chosen"] = list(choose_variant(scores))
    kbooks, implicit, refusals, _ = CAUSES.material("test")
    seen = read(CAUSES.RAW)["results"]
    if encoder:  # nearness in meaning needs the model
        found = leaks(implicit, encoder)
        clean = [t for t in implicit if t["id"] not in found]
        kept = {arm: {t["id"]: rows[t["id"]] for t in clean} for arm, rows in seen["implicit"].items()}
        out["leaks"] = found
        out["without_leaks"] = {
            "negatives": sum(not t["gold"] for t in clean), "arms": CAUSES.score_implicit(clean, kept),
            "causes": CAUSES.score_causes(clean, seen["diagnosis"])}
    out["negation"] = {}
    for arm, rows in seen["negation"].items():
        ok = [t for t in refusals if CAUSES.verdict(t, rows[t["id"]]) == "ok"]
        extra = [t["id"] for t in ok if set(rows[t["id"]]["cards"]) - {t["gold"]}]
        out["negation"][arm] = {"n": len(refusals), "reported": len(ok), "right_and_nothing_else": len(ok) - len(extra), "extra": extra}
    return out


# -- cost -------------------------------------------------------------------------------------

def cost(life, implicit):
    """CPU of each operation apart, arms interleaved so that a busy moment hits them all."""
    out = {"load_before": [round(v, 2) for v in os.getloadavg()], "ms": {}}
    for backend, encoder, rounds in (("lexical", None, ROUNDS), ("e5", backends.E5(), 1)):
        spent = {}
        for shelf, mine in shelves(*life, encoder):
            for _ in range(rounds):
                for t in mine:
                    kind = "e5" if encoder else "core"
                    router, budget = shelf.router(kind, "dated", t), shelf.budget(t)
                    key = next(iter(router.docs))
                    steps = {"open the router": lambda: shelf.router(kind, "dated", t),
                             "route": lambda: router.route(t["query"], budget, estimate, exclude=shelf.profile.private),
                             "search": lambda: search(router, kind, t["query"]), "read": lambda: section(router, key)}
                    if not encoder:
                        steps.update({"bm25 route": lambda: bm25(router, t["query"], budget, CHOSEN),
                                      "bm25 search": lambda: search(router, "bm25", t["query"])})
                    for name, step in steps.items():
                        spent.setdefault(name, []).append(LIFE.timed(step)[1] * 1000)
        for name, values in spent.items():
            low, mid, high = statistics.quantiles(values, n=4)
            out["ms"][f"{backend}: {name}"] = {"median": round(mid, 3), "quartiles": [round(low, 3), round(high, 3)], "n": len(values)}
    out["load_after"] = [round(v, 2) for v in os.getloadavg()]
    return out


# -- commands ----------------------------------------------------------------------------------

def hashes():
    return {f: digest((HERE / f).read_bytes()) for f in INPUTS}


def drift(before, after=None):
    """Engine files that changed since a freeze. Not an error: the replay says whether it matters."""
    after = LIFE.sources() if after is None else after
    return sorted(f for f in {*before, *after} if before.get(f) != after.get(f))


def drifts():
    """The same question for every frozen study, this one included."""
    out = {}
    for name in ("implicit", "lifecycle", "causes", "addendum"):
        path = HERE.parent / name / "FROZEN.json"
        if path.exists() and isinstance(read(path).get("source"), dict):
            out[name] = drift(read(path)["source"])
    return out


def report(life, implicit, encoder):
    raw = read(RAW)["results"]
    out = {"new": {"lifecycle": score_lifecycle(life[1], life[2], raw["lifecycle"]),
                   "implicit": CAUSES.score_implicit(implicit[1], raw["implicit"])}, "again": again(encoder)}
    if AGENT.exists():
        data = read(AGENT)
        out["new"]["retries"] = score_retries(life[1], life[2], data["retries"])
        out["new"]["menus"] = score_menus(implicit[0], implicit[1], raw["implicit"], data["menus"])
    return json.loads(json.dumps(out))


def verify(life, implicit, encoder):
    frozen, raw, data, link = read(FROZEN), read(RAW), read(AGENT), digest(FROZEN.read_bytes())
    require(all(read(p)["freeze"] == link for p in (RAW, AGENT, COST)), "a raw file belongs to another freeze")
    require(raw["source"] == frozen["source"], "measured with another engine than the frozen one")
    replay = {"lifecycle": run_lifecycle(*life, encoder), "implicit": run_implicit(*implicit, encoder)}
    for part, arms in replay.items():
        for name, rows in arms.items():
            require(rows == raw["results"][part][name], f"replay differs: {part} {name}")
    for ranker, t, router, first in contexts(*life, encoder):
        for policy in POLICIES:
            row = data["retries"][ranker][policy][t["id"]]
            require(row["context"] == digest(first.encode()), f"context {ranker} {t['id']}")
            key = retry_card(router, ranker, policy, t["query"], first) if "NOT FOUND" in row["first"].upper() else None
            require(row["added"] == key, f"retry {ranker} {policy} {t['id']}")
    known, got = read(SUMMARY), report(life, implicit, encoder)
    if not encoder:  # what needs the model is left out on both sides, and said below
        for s in (known, got):
            s["again"].pop("leaks", None), s["again"].pop("without_leaks", None)
    require(known == got, "summary differs from the raw data")
    require(tuple(got["again"]["bm25_chosen"]) == CHOSEN, "CHOSEN is not what the rule gives")
    for name, files in drifts().items():
        print(f"engine since the {name} freeze: " + (f"{len(files)} file(s) changed ({', '.join(files)})" if files else "unchanged"))
    n = sum(map(len, (r for arms in replay.values() for r in arms.values())))
    print(f"Addendum OK ({n} contexts replayed, model answers re-graded, not replayed)" if encoder else
          f"Addendum partial: {n} lexical contexts replayed. The E5 arms and leaked anchors need the pinned model")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["dev", "freeze", "measure", "agent", "cost", "report", "verify"])
    parser.add_argument("--gguf")
    parser.add_argument("--llama-server", default=shutil.which("llama-server"))
    args = parser.parse_args()
    encoder = LIFE.memo(backends.E5()) if backends.e5_available() else None
    if args.command == "dev":
        print(json.dumps(again(encoder), indent=1, ensure_ascii=False))
        return
    require(encoder or args.command == "verify", "this command needs the e5 extra and the pinned model")
    life, implicit = material(), implicit_material()
    if args.command == "freeze":
        require(not any(p.exists() for p in (RAW, AGENT, COST, SUMMARY)), "results already exist")
        require(not (found := leaks(implicit[1], encoder)), f"requests too close to a built-in anchor: {found}")
        require(tuple(again(None)["bm25_chosen"]) == CHOSEN, "CHOSEN is not what the rule gives")
        write_once(FROZEN, {"created": now(), "files": hashes(), "source": LIFE.sources(), "model": backends.E5_REVISION})
        return
    frozen = read(FROZEN)
    require(frozen["files"] == hashes(), "frozen inputs changed")
    if args.command == "verify":
        return verify(life, implicit, encoder)
    if args.command == "report":
        SUMMARY.unlink(missing_ok=True)
        return write_once(SUMMARY, report(life, implicit, encoder))
    require(not drift(frozen["source"]), "engine changed since the freeze")
    stamp = {"created": now(), "freeze": digest(FROZEN.read_bytes()), "source": LIFE.sources()}
    if args.command == "measure":
        write_once(RAW, {**stamp, "results": {"lifecycle": run_lifecycle(*life, encoder), "implicit": run_implicit(*implicit, encoder)}})
    elif args.command == "agent":
        require(args.gguf and args.llama_server, "agent needs --gguf and llama-server")
        write_once(AGENT, {**stamp, **run_agent(life, implicit, read(RAW)["results"]["implicit"], args.llama_server, args.gguf)})
    else:
        write_once(COST, {**stamp, **cost(life, implicit)})


if __name__ == "__main__":
    main()
