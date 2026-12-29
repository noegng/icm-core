#!/usr/bin/env python3
"""Why implicit and negated requests fail: causes, opt-in remedies, single-use freeze and replay.

Usage: study.py dev | detail | freeze | measure | choose --gguf FILE | verify
'dev' and 'detail' use the development split only ('dev --gguf FILE' also asks the model).
'choose' lets a local model pick a card from each menu, once. 'verify' never writes.
The E5 arms need the e5 extra and the pinned model (ICM_MODEL_DIR or the default cache).
"""

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import platform
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import tomllib
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path.insert(0, str(SRC))

from icm_core import backends, enrich, negation, store
from icm_core.backends import estimate
from icm_core.engine import Router, strip_negations
from icm_core.profile import NEGATIVE_ANCHORS, Profile, negation_pattern
from icm_core.text import SPLIT, words

BUDGET = 2000
# arm: (backend, options). 0: no phrasing. M: phrasings and the menu as they are (it lists rule
# texts only). MI: the menu also lists the cards whose phrasings are close.
IMPLICIT = {
    "L0": ("lexical", {}),
    "LM": ("lexical", {"menu": True, "intents": True}),
    "LMI": ("lexical", {"menu": True, "intents": True, "intent_menu": True}),
    "E0": ("e5", {}),
    "EM": ("e5", {"menu": True, "intents": True}),
    "EMI": ("e5", {"menu": True, "intents": True, "intent_menu": True}),
}
NEGATION = {
    "L-off": ("lexical", {"tags": True}),
    "L-local": ("lexical", {"tags": True, "negation": "local"}),
    "L-extended": ("lexical", {"tags": True, "negation": "extended"}),
    "E-off": ("e5", {"tags": True}),
    "E-local": ("e5", {"tags": True, "negation": "local"}),
    "E-extended": ("e5", {"tags": True, "negation": "extended"}),
}
# Refusals and look-alikes judged on their form alone. Rounds 1 and 2 served development.
FORMS = {
    "1": {"billing/": ["billing", "invoices?", "facturation", "factures?"], "support/": ["support", "tickets?"]},
    "2": {"kitchen/": ["kitchens?", "recipes?", "cuisine", "recettes?"],
          "delivery/": ["deliver(?:y|ies)", "couriers?", "livraisons?", "livreurs?"]},
    "3": {"garden/": ["gardens?", "jardins?"], "parking/": ["parkings?"]},
}
FLOORS = (0.84, 0.85, 0.86, 0.87, 0.88, 0.89, 0.9)
INPUTS = ("PROTOCOL.md", "handbooks.json", "implicit-dev.tsv", "implicit-test.tsv",
          "negation-dev.tsv", "negation-test.tsv", "forms-dev.tsv", "forms-test.tsv", "study.py")
FROZEN, RAW, SUMMARY = HERE / "FROZEN.json", HERE / "observations.json", HERE / "summary.json"
CHOICES = HERE / "choices.json"
CHOOSERS = ("LM", "LMI", "EM", "EMI")
PROMPT = ("You receive a request and a numbered list of handbook rules. People describe a situation "
          "without naming the rule; an example in parentheses shows how they may put it. "
          "Reply with the number of the rule that covers the situation. "
          "Reply 0 when no rule covers it. Reply with the number only.")
NEGATIVES = ("unrelated", "near")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_once(path, data):
    require(not path.exists(), f"{path.name} already exists")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# -- material ----------------------------------------------------------------

def rows(name, width):
    with (HERE / name).open(encoding="utf-8") as fh:
        out = list(csv.reader(fh, delimiter="\t"))
    require(all(len(r) == width for r in out), f"{name}: {width} columns expected")
    return out


def material(split):
    books = read(HERE / "handbooks.json")
    implicit, refusals, seen = [], [], set()

    def path(book, card):
        require(books[book]["split"] == split, f"{book} does not belong to the {split} split")
        return f"{books[book]['cards'][card]['folder']}/{card}.md"

    for n, (book, stratum, gold, query) in enumerate(rows(f"implicit-{split}.tsv", 4), 1):
        require((stratum in NEGATIVES) == (not gold), f"implicit {n}: gold only for positives")
        task = {"id": f"{book}-i{n:03d}", "book": book, "family": stratum, "query": query,
                "gold": path(book, gold) if gold else None}
        if stratum == "implicit":
            card = books[book]["cards"][gold]
            label = words(" ".join([card["title"], *card["tags"]]))
            require(not label & words(query), f"{task['id']}: an implicit request uses a label word")
        implicit.append(task)
    for n, (book, kind, family, folder, gold, query) in enumerate(rows(f"negation-{split}.tsv", 6), 1):
        require(kind in ("drop", "keep") and f"{folder}/" in books[book]["negations"], f"negation {n}: bad row")
        gold = path(book, gold)
        require(gold.startswith(f"{folder}/") == (kind == "keep") or family == "symptom",
                f"negation {n}: gold and folder disagree")
        refusals.append({"id": f"{book}-n{n:03d}", "book": book, "family": family, "kind": kind,
                         "folder": f"{folder}/", "query": query, "gold": gold})
    intents = {i.casefold() for b in books.values() for c in b["cards"].values() for i in c["intents"]}
    for t in implicit + refusals:
        q = t["query"].casefold()
        require(q not in seen and q not in intents, f"{t['id']}: duplicate request or copy of an intent")
        seen.add(q)
    forms = [{"id": f"form-{r}-{n:03d}", "round": r, "kind": kind, "query": query}
             for n, (r, kind, query) in enumerate(rows(f"forms-{split}.tsv", 3), 1)]
    require(all(t["kind"] in ("drop", "keep") and (t["round"] == "3") == (split == "test") for t in forms), "bad form")
    return books, implicit, refusals, forms


# -- libraries ---------------------------------------------------------------

def write_library(root, book, options):
    root.mkdir()
    (root / "CONTEXT.md").write_text(f"# Handbook\n\n{book['root']}\n", encoding="utf-8")
    for folder, rules in book["folders"].items():
        (root / folder).mkdir()
        (root / folder / "CONTEXT.md").write_text(f"# {folder.title()}\n\n{rules}\n", encoding="utf-8")
    for key, card in book["cards"].items():
        # Authors often tag a card with its domain: a refused domain word then reaches its cards.
        tags = card["tags"] + ([book["domain_tags"][card["folder"]]] if options.get("tags") else [])
        front = [f'description: "{card["title"]}."', "tags: [" + ", ".join(tags) + "]"]
        if options.get("intents"):
            front += ["intents:"] + [f'  - "{i}"' for i in card["intents"]]
        text = "---\n" + "\n".join(front) + f"\n---\n# {card['title']}\n\n## Rule\n\n{card['body']}\n"
        (root / card["folder"] / f"{key}.md").write_text(text, encoding="utf-8")
    profile = ["version = 1", f"budget = {BUDGET}"]
    if options.get("menu"):
        profile.append("hint_on_miss = true")
    if options.get("negation") == "extended":
        profile.append('negation = "extended"')
    if options.get("intent_menu"):
        profile += ["[intents]", "menu = true"]
    if options.get("negation"):
        for prefix, terms in book["negations"].items():
            profile += ["[[negation_domains]]", f'prefix = "{prefix}"', f"terms = {json.dumps(terms)}"]
    (root / "icm.toml").write_text("\n".join(profile) + "\n", encoding="utf-8")


def run(books, tasks, arms, encoder):
    out = {}
    for arm, (backend, options) in arms.items():
        out[arm] = {}
        for name in sorted({t["book"] for t in tasks}):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "lib"
                write_library(root, books[name], options)
                profile = Profile(tomllib.loads((root / "icm.toml").read_text(encoding="utf-8")))
                encode = encoder if backend == "e5" else None
                db = store.connect(Path(tmp) / "state" / "index.sqlite")
                store.refresh(root, db, encode, backend, write_catalogs=False,
                              compiled=enrich.load(root / profile.compiled), anchors=profile.anchors)
                router = Router(db, encode, profile)
                for t in tasks:
                    if t["book"] == name:
                        r = router.route(t["query"], BUDGET, estimate, exclude=())
                        out[arm][t["id"]] = {
                            "cards": sorted({i["id"].split("#")[0] for i in r["selection"]}),
                            "via": sorted({i.get("via", "rank") for i in r["selection"]}),
                            "menu": [s["id"].split("#")[0] for s in r.get("suggestions", [])],
                            "menu_text": r.get("suggestions_text", ""), "uncertain": len(r["incertain"]), "tokens": r["tokens"],
                            "menu_tokens": r.get("suggestions_tokens", 0),
                            "context": digest(r["contexte"].encode()),
                        }
                db.close()
    return out


def diagnose(books, tasks, encoder):
    """Where the right phrasing and the right rule text rank for E5, whatever the floors say."""
    vectors, out = {}, {}

    def vector(text):
        if text not in vectors:
            vectors[text] = encoder(text)
        return vectors[text]

    anchors = [vector(f"query: {a}") for a in NEGATIVE_ANCHORS]
    for t in tasks:
        cards = books[t["book"]]["cards"]
        q = vector(f"query: {t['query']}")
        near = {f"{c['folder']}/{k}.md": max(float(vector(f"query: {i}") @ q) for i in c["intents"])
                for k, c in cards.items()}
        text = {f"{c['folder']}/{k}.md": float(vector(f"passage: {c['title']}. {c['body']}") @ q)
                for k, c in cards.items()}
        by_phrase, by_text = (sorted(d, key=lambda k: (-d[k], k)) for d in (near, text))
        out[t["id"]] = {
            "phrase": by_phrase[0], "text": by_text[0], "value": round(near[by_phrase[0]], 4),
            "lead": round(near[by_phrase[0]] - near[by_phrase[1]], 4),
            "over_anchor": round(near[by_phrase[0]] - max(float(a @ q) for a in anchors), 4),
            "gold_phrase_rank": by_phrase.index(t["gold"]) + 1 if t["gold"] else None,
            "gold_text_rank": by_text.index(t["gold"]) + 1 if t["gold"] else None,
        }
    return out


def judge_forms(tasks):
    """Does each parser see a refusal? Nothing is routed here."""
    out = {"local": {}, "extended": {}}
    for t in tasks:
        terms = FORMS[t["round"]]
        for name, parse, compiled in (("local", strip_negations, negation_pattern), ("extended", negation.strip, negation.targets)):
            domains = [(p, compiled(w)) for p, w in terms.items()]
            refused = set()
            for part in filter(str.strip, SPLIT.split(t["query"])):
                refused |= parse(part.strip(), domains)[1]
            out[name][t["id"]] = bool(refused)
    return out


# -- scoring -----------------------------------------------------------------

def sign_p(wins, losses):
    n = wins + losses
    return 1.0 if n == 0 else sum(math.comb(n, k) for k in range(wins, n + 1)) / 2 ** n


def score_implicit(tasks, results):
    out = {}
    for arm, got in results.items():
        stats = {}
        for family in ("implicit", "direct", *NEGATIVES):
            some = [t for t in tasks if t["family"] == family]
            r = [got[t["id"]] for t in some]
            stats[family] = {
                "n": len(some),
                "loaded": sum(t["gold"] in x["cards"] for t, x in zip(some, r)),
                "wrong": sum(any(c != t["gold"] for c in x["cards"]) for t, x in zip(some, r)),
                "listed": sum(t["gold"] not in x["cards"] and t["gold"] in x["menu"] for t, x in zip(some, r)),
                "menus": sum(bool(x["menu"]) for x in r),
            }
        stats["tokens"] = sum(x["tokens"] for x in got.values())
        stats["menu_tokens"] = sum(x["menu_tokens"] for x in got.values())
        out[arm] = stats
    return out


def score_causes(tasks, seen):
    """The causes, and what loading the best phrasing under a lower floor would have cost."""
    wanted = [t for t in tasks if t["family"] == "implicit"]
    others = [t for t in tasks if t["family"] in NEGATIVES]
    out = {"implicit": len(wanted), "negatives": len(others),
           "gold_phrase_first": sum(seen[t["id"]]["gold_phrase_rank"] == 1 for t in wanted),
           "gold_phrase_in_3": sum(seen[t["id"]]["gold_phrase_rank"] <= 3 for t in wanted),
           "gold_text_first": sum(seen[t["id"]]["gold_text_rank"] == 1 for t in wanted),
           "gold_text_in_3": sum(seen[t["id"]]["gold_text_rank"] <= 3 for t in wanted), "alternatives": {}}

    def outcome(accept):
        hits = [t for t in wanted if accept(seen[t["id"]])]
        return {"right": sum(seen[t["id"]]["phrase"] == t["gold"] for t in hits),
                "wrong": sum(seen[t["id"]]["phrase"] != t["gold"] for t in hits),
                "negatives": sum(accept(seen[t["id"]]) for t in others)}
    for floor in FLOORS:
        out["alternatives"][f"floor {floor}"] = outcome(
            lambda r, f=floor: r["value"] >= f and r["over_anchor"] >= 0.02 and r["lead"] >= 0.01)
    out["alternatives"]["phrase and text agree, floor 0.84"] = outcome(
        lambda r: r["phrase"] == r["text"] and r["value"] >= 0.84 and r["over_anchor"] >= 0.02)
    return out


def score_forms(tasks, results):
    return {name: {f"{kind} round {r}": [sum(got[t["id"]] == (kind == "drop") for t in tasks if (t["round"], t["kind"]) == (r, kind)),
                                         sum((t["round"], t["kind"]) == (r, kind) for t in tasks)]
                   for r in sorted({t["round"] for t in tasks}) for kind in ("drop", "keep")}
            for name, got in results.items()}


def verdict(task, row):
    """ok, leak (the refused folder was served), removed or missing (the wanted card was not)."""
    if task["kind"] == "drop" and any(c.startswith(task["folder"]) for c in row["cards"]):
        return "leak"
    if task["gold"] in row["cards"]:
        return "ok"
    return "missing" if task["kind"] == "drop" else "removed"


def score_negation(tasks, results):
    out = {}
    for arm, got in results.items():
        stats = {}
        for t in tasks:
            v = verdict(t, got[t["id"]])
            for key in (t["kind"], f"{t['kind']}/{t['family']}"):
                stats.setdefault(key, {"n": 0, "ok": 0, "leak": 0, "missing": 0, "removed": 0})
                stats[key]["n"] += 1
                stats[key][v] += 1
        stats["uncertain"] = sum(r["uncertain"] > 0 for r in got.values())
        out[arm] = stats
    return out


def compare(tasks, results, new, base, good, harm):
    """Paired wins and losses. ``harm`` lists new damage, whatever the wins."""
    wins, losses, harms = [], [], []
    for t in tasks:
        a, b = results[new][t["id"]], results[base][t["id"]]
        wins += [t["id"]] if good(t, a) and not good(t, b) else []
        losses += [t["id"]] if good(t, b) and not good(t, a) else []
        harms += [t["id"]] if harm(t, a) and not harm(t, b) else []
    p = sign_p(len(wins), len(losses))
    return {"base": base, "wins": wins, "losses": losses, "harms": harms, "p_one_sided": round(p, 6),
            "adopt": bool(wins) and not losses and not harms and p < 0.05}


def decide(implicit, refusals, results):
    def seen(t, r):
        return bool(t["gold"]) and (t["gold"] in r["cards"] or t["gold"] in r["menu"])

    def wrong(t, r):
        return any(c != t["gold"] for c in r["cards"])

    def fine(t, r):
        return verdict(t, r) == "ok"

    def damage(t, r):
        return verdict(t, r) in ("leak", "removed")

    i, n = results["implicit"], results["negation"]
    return {
        "LMI": compare(implicit, i, "LMI", "LM", seen, wrong),
        "EMI": compare(implicit, i, "EMI", "EM", seen, wrong),
        "L-extended": compare(refusals, n, "L-extended", "L-local", fine, damage),
        "E-extended": compare(refusals, n, "E-extended", "E-local", fine, damage),
    }


def summarize(tasks, results):
    implicit, refusals, forms = tasks
    return {"implicit": score_implicit(implicit, results["implicit"]),
            "causes": score_causes(implicit, results["diagnosis"]),
            "negation": score_negation(refusals, results["negation"]),
            "forms": score_forms(forms, results["forms"]),
            "decisions": decide(implicit, refusals, results)}


def run_all(books, tasks):
    encoder, (implicit, refusals, forms) = backends.E5(), tasks
    return {"implicit": run(books, implicit, IMPLICIT, encoder), "negation": run(books, refusals, NEGATION, encoder),
            "diagnosis": diagnose(books, implicit, encoder), "forms": judge_forms(forms)}


# -- a local model picks from the menu ----------------------------------------

def choose(tasks, results, server, gguf):
    """One call per menu. Reuses the llama.cpp server wrapper of benchmark/lifecycle."""
    spec = importlib.util.spec_from_file_location("lifecycle_study", HERE.parent / "lifecycle" / "study.py")
    other = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(other)
    model, out, known = other.Model(server, gguf), {}, {}
    try:
        for arm in CHOOSERS:
            out[arm] = {}
            for t in tasks:
                row = results[arm][t["id"]]
                if not row["menu"] or row["cards"]:
                    continue
                lines = [f"{n}. {line.split(' — ', 1)[1]}" for n, line in enumerate(row["menu_text"].splitlines()[1:], 1)]
                user = f"Request: {t['query']}\n\nRules:\n" + "\n".join(lines)
                if user not in known:
                    body = {"messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": user}],
                            **other.DECODING}
                    request = urllib.request.Request(model.base + "/v1/chat/completions", json.dumps(body).encode(),
                                                     {"Content-Type": "application/json"})
                    start = time.perf_counter()
                    with urllib.request.urlopen(request, timeout=120) as reply:
                        data = json.loads(reply.read())
                    known[user] = {"answer": re.sub(r"<think>.*?</think>", "", data["choices"][0]["message"].get("content")
                                                    or "", flags=re.S).strip(),
                                   "tokens": data["usage"]["prompt_tokens"] + data["usage"]["completion_tokens"],
                                   "wall_s": round(time.perf_counter() - start, 3)}
                out[arm][t["id"]] = known[user]
    finally:
        model.close()
    return out


def picked(row, answer):
    found = re.search(r"\d+", answer)
    n = int(found.group()) if found else 0
    return row["menu"][n - 1] if 0 < n <= len(row["menu"]) else None


def score_choices(tasks, results, choices):
    out = {}
    for arm, got in choices.items():
        stats = {"right": 0, "wrong": 0, "passed": 0, "negatives_loaded": 0, "negatives_passed": 0, "no_menu_or_loaded": 0}
        for t in tasks:
            if t["id"] not in got:
                stats["no_menu_or_loaded"] += 1
                continue
            card = picked(results[arm][t["id"]], got[t["id"]]["answer"])
            if t["gold"]:
                stats["right" if card == t["gold"] else "wrong" if card else "passed"] += 1
            else:
                stats["negatives_loaded" if card else "negatives_passed"] += 1
        out[arm] = {**stats, "tokens": sum(r["tokens"] for r in got.values())}
    return out


# -- commands ----------------------------------------------------------------

def hashes():
    return {f: digest((HERE / f).read_bytes()) for f in INPUTS}


def sources():
    return {p.name: digest(p.read_bytes()) for p in sorted((SRC / "icm_core").glob("*.py"))}


def verify(books, tasks, frozen):
    data = read(RAW)
    require(data["freeze"] == digest(FROZEN.read_bytes()), "unlinked observations")
    require(datetime.fromisoformat(data["created"]) >= datetime.fromisoformat(frozen["created"])
            and data["source"] == frozen["source"], "provenance mismatch")
    replay = run_all(books, tasks)
    for part in ("implicit", "negation"):
        for arm, got in data["results"][part].items():
            for key, row in got.items():
                require(row == replay[part][arm][key], f"replay differs at {key}/{arm}")
    require(data["results"] == replay, "observations and replay differ")
    require(summarize(tasks, data["results"]) == read(SUMMARY), "summary differs from raw data")
    if CHOICES.exists():
        chosen = read(CHOICES)
        require(chosen["freeze"] == digest(FROZEN.read_bytes()) and chosen["observations"] == digest(RAW.read_bytes()),
                "unlinked choices")
        require(chosen["summary"] == score_choices(tasks[0], data["results"]["implicit"], chosen["rows"]), "choices summary")
    print(f"Causes OK ({len(tasks[0])} implicit × {len(IMPLICIT)} arms, {len(tasks[1])} negation × "
          f"{len(NEGATION)} arms, {len(tasks[2])} forms, all replayed)")


def show(summary):
    for arm, s in summary["implicit"].items():
        cells = " ".join(f"{f}:{s[f]['loaded']}+{s[f]['listed']}/{s[f]['n']} wrong {s[f]['wrong']} menus {s[f]['menus']};"
                         for f in ("implicit", "direct", *NEGATIVES))
        print(f"{arm:4} {cells} tokens {s['tokens']}")
    for arm, s in summary["negation"].items():
        print(f"{arm:11}", " ".join(f"{k}:{v['ok']}/{v['n']}" for k, v in s.items() if isinstance(v, dict)),
              "uncertain", s["uncertain"])
    print("causes", {k: v for k, v in summary["causes"].items() if k != "alternatives"})
    for name, row in summary["causes"]["alternatives"].items():
        print("   ", name, row)
    print("forms", summary["forms"])
    for arm, d in summary["decisions"].items():
        print(f"{arm:11} vs {d['base']}: +{len(d['wins'])} -{len(d['losses'])} harms {d['harms']} "
              f"p={d['p_one_sided']} adopt={d['adopt']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["dev", "detail", "freeze", "measure", "choose", "verify"])
    parser.add_argument("--gguf")
    parser.add_argument("--llama-server", default=shutil.which("llama-server"))
    args = parser.parse_args()
    cmd = args.command
    books, *tasks = material("dev" if cmd in ("dev", "detail") else "test")
    if cmd in ("dev", "detail"):
        results = run_all(books, tasks)
        if cmd == "detail":
            for part, some in (("implicit", tasks[0]), ("negation", tasks[1])):
                for t in some:
                    print(t["id"], t["family"], t.get("kind", ""), t["gold"], "|", t["query"])
                    for arm, got in results[part].items():
                        r = got[t["id"]]
                        mark = verdict(t, r) if part == "negation" else ""
                        print(f"    {arm:11} {mark:8} {r['cards']} {r['via']} menu={r['menu']}")
            for t in tasks[2]:
                print(t["id"], t["kind"], {k: v[t["id"]] == (t["kind"] == "drop") for k, v in results["forms"].items()}, t["query"])
        show(summarize(tasks, results))
        if args.gguf:
            answers = choose(tasks[0], results["implicit"], args.llama_server, args.gguf)
            print(json.dumps(score_choices(tasks[0], results["implicit"], answers), indent=1))
        return
    if cmd == "freeze":
        require(not RAW.exists() and not SUMMARY.exists(), "results already exist")
        write_once(FROZEN, {"created": now(), "files": hashes(), "source": sources(),
                            "model": backends.E5_REVISION})
        print("Frozen", digest(FROZEN.read_bytes()))
        return
    frozen = read(FROZEN)
    require(frozen["files"] == hashes(), "frozen inputs changed")
    if cmd == "measure":
        require(not RAW.exists() and not SUMMARY.exists(), "results already exist")
        require(sources() == frozen["source"], "engine changed since the freeze")
        start = now()
        results = run_all(books, tasks)
        write_once(RAW, {"created": start, "freeze": digest(FROZEN.read_bytes()), "source": sources(),
                         "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                         "system": platform.system(), "machine": platform.machine(), "results": results})
        write_once(SUMMARY, summarize(tasks, results))
        show(read(SUMMARY))
        return
    if cmd == "choose":
        require(args.gguf and args.llama_server, "choose needs --gguf and llama-server")
        results, start = read(RAW)["results"]["implicit"], now()
        got = choose(tasks[0], results, args.llama_server, args.gguf)
        write_once(CHOICES, {"created": start, "freeze": digest(FROZEN.read_bytes()), "observations": digest(RAW.read_bytes()),
                             "model": {"file": Path(args.gguf).name, "sha256": digest(Path(args.gguf).read_bytes())},
                             "prompt": PROMPT, "rows": got, "summary": score_choices(tasks[0], results, got)})
        print(json.dumps(read(CHOICES)["summary"], indent=1))
        return
    verify(books, tasks, frozen)


if __name__ == "__main__":
    main()
