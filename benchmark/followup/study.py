#!/usr/bin/env python3
"""Offline, single-use freeze and measurement. 'verify' never writes results."""

import argparse
import csv
import hashlib
import json
import platform
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path[:0] = [str(SRC), str(HERE)]

from experiment import ARMS, BUDGET, Candidate, estimate, library, phrase
from score import NEGATIVES, summarize

SIZES = {"direct": 12, "body": 10, "multi": 4, "verb": 10, "control": 8, "outside": 8, "guard": 5, "blocked": 3}
INPUTS = ("handbooks.json", "dev.tsv", "test.tsv", "PROTOCOL.md", "experiment.py", "study.py", "score.py",
          "../tasks/dev.json", "../tasks/test.json")
FROZEN = HERE / "FROZEN.json"
RAW = HERE / "observations.json"
SUMMARY = HERE / "summary.json"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_once(path, data, indent=2):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(data, out, sort_keys=True, indent=indent, ensure_ascii=False, allow_nan=False)
        out.write("\n")


def now():
    return datetime.now(timezone.utc).isoformat()


def hashes():
    return {f: digest((HERE / f).read_bytes()) for f in INPUTS}


def sources():
    return {p.name: digest(p.read_bytes()) for p in sorted((SRC / "icm_core").glob("*.py"))}


def material(split):
    books = read(HERE / "handbooks.json")
    seen, keys = set(), set()
    for part in ("test", "dev"):
        old = read(HERE.parent / "tasks" / (part + ".json"))
        seen.update(phrase(t["request"]) for t in old["tasks"])
    sets = {}
    for part in ("dev", "test"):
        with (HERE / f"{part}.tsv").open(encoding="utf-8") as src:
            tasks = list(csv.DictReader(src, delimiter="\t"))
        for t in tasks:
            key, book, query = t["id"], t["book"], phrase(t["query"])
            require(key and key not in keys and query.strip() and query not in seen, f"overlap at {key}")
            keys.add(key)
            seen.add(query)
            require((book == "dev") == (part == "dev") and book in books, f"wrong handbook at {key}")
            gold = [] if t["gold"] == "-" else t["gold"].split(",")
            cards = books[book]["cards"]
            require(len(set(gold)) == len(gold) and set(gold) <= set(cards) - {"private"}, f"bad gold at {key}")
            require(len(gold) == (0 if t["group"] in NEGATIVES else 2 if t["group"] == "multi" else 1),
                    f"wrong gold count at {key}")
            require(not any(phrase(body) in query for _, body in cards.values()), f"answer leak at {key}")
            t["gold"] = gold
        sets[part] = tasks
    require(len(sets["dev"]) == 4 and len(sets["test"]) == 120, "unexpected size")
    for book in ("sky", "ink"):
        require(Counter(t["group"] for t in sets["test"] if t["book"] == book) == SIZES, "wrong stratum sizes")
    return books, sets[split]


def observe(result, book, root):
    text = result["contexte"]
    delivered = sorted(k for k, (_, body) in book["cards"].items() if body in text)
    declared = sorted(Path(s.split("#")[0]).stem for item in result["selection"] for s in item["sections"])
    require(delivered == declared and "private" not in delivered and "### reserved/" not in text, "card mismatch")
    require(result["tokens"] == estimate(text) <= BUDGET, "invalid estimated budget")
    require(text.count(root) <= 1 and (not delivered or root in text), "root missing or duplicated")
    require(all(result["incertain"] for item in result["selection"] if item.get("body_only")), "unmarked fallback")
    return {"cards": delivered, "root": root in text, "tokens": result["tokens"], "budget": result["budget"],
            "sha256": digest(text.encode())}


def boundaries(book):
    with library(book) as (db, config, root):
        trial = Candidate(db, config, root, "RWB")
        for query in ("", "ok", "/help"):
            require(root not in trial.route(query)["contexte"], "root on a control message")
        for query, skipped in (("Unknown question", "CONTEXT.md"), ("A numbered crate", "rules/stock.md#0")):
            result = trial.route(query, 1)
            require(not result["contexte"] and skipped in result["hors_budget"], "budget fallback failed")


def run(books, tasks, repeats):
    results = {a: {} for a in ARMS}
    for name in sorted({t["book"] for t in tasks}):
        book = books[name]
        with library(book) as (db, config, root):
            variants = {arm: Candidate(db, config, root, arm) for arm in ARMS}
            for i, t in enumerate(tasks):
                if t["book"] != name:
                    continue
                key = t["id"]
                for rep in range(repeats + 1):
                    offset = (i + rep) % len(ARMS)
                    for arm in ARMS[offset:] + ARMS[:offset]:
                        start = time.perf_counter_ns()
                        result = variants[arm].route(t["query"])
                        us = (time.perf_counter_ns() - start) / 1000
                        row = observe(result, book, root)
                        if not rep:
                            results[arm][key] = {**row, "us": []}
                        else:
                            original = results[arm][key]
                            require(row == without_time(original), f"unstable routing for {arm}/{key}")
                            original["us"].append(us)
    return results


def without_time(row):
    return {k: v for k, v in row.items() if k != "us"}


def verify(books, tasks, frozen):
    data = read(RAW)
    require(data["freeze"] == digest(FROZEN.read_bytes()), "unlinked observations")
    require(datetime.fromisoformat(data["created"]) > datetime.fromisoformat(frozen["created"])
            and data["source"] == frozen["source"], "provenance mismatch")
    observed = data["results"]
    require(set(observed) == set(ARMS), "conditions missing")
    replay = run(books, tasks, 0)
    for arm, rows in observed.items():
        require(set(rows) == set(replay[arm]), f"incomplete arm {arm}")
        for key, row in rows.items():
            require(len(row["us"]) == 5 and all(0 < x < 1e9 for x in row["us"]), "invalid timing")
            require(without_time(row) == without_time(replay[arm][key]), f"replay differs at {key}/{arm}")
    require(summarize(tasks, observed) == read(SUMMARY), "summary differs from raw data")
    print(f"Ablations OK ({len(tasks)} tasks × {len(ARMS)} arms, all contexts replayed)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["dev", "freeze", "measure", "verify"])
    cmd = parser.parse_args().command
    books, tasks = material("dev" if cmd == "dev" else "test")
    boundaries(books["dev"])
    if cmd == "dev":
        print(json.dumps(summarize(tasks, run(books, tasks, 2))["arms"], indent=2))
    elif cmd == "freeze":
        require(not RAW.exists() and not SUMMARY.exists(), "results already exist")
        write_once(FROZEN, {"created": now(), "files": hashes(), "source": sources()})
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
        results = run(books, tasks, 5)
        write_once(RAW, {"created": start, "freeze": digest(FROZEN.read_bytes()), "source": sources(),
                         "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                         "system": platform.system(), "machine": platform.machine(), "results": results}, indent=None)
        write_once(SUMMARY, summarize(tasks, results))
        verify(books, tasks, frozen)


if __name__ == "__main__":
    main()
