#!/usr/bin/env python3
"""Two faults found in the frozen addendum script, corrected here, and what they change.

sensitivity.py report        write sensitivity.json, once
sensitivity.py verify        compute everything again and compare; never writes

1. With the ``clause`` cut, BM25 left a refused folder out of the clause that refuses it only.
2. The menu prompt spoke of examples as soon as a menu held a parenthesis, wherever it came from.

``study.py`` is frozen and keeps both. New runs should use ``FIXED`` and ``menu_prompt`` from
this file. Without the e5 extra and its model, the anchor check is skipped and ``verify`` says so.
"""

import argparse
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULT = HERE / "sensitivity.json"


def load():
    """A private copy of the frozen study: correcting one never changes the other."""
    spec = importlib.util.spec_from_file_location("addendum_study", HERE / "study.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FROZEN, FIXED = load(), load()


# -- the two corrections --------------------------------------------------------------

def bm25_ranking(router, query, cut):
    """As in the study, but a folder refused anywhere in the request is out of every clause, as in Core."""
    prof = router.profile
    parts = [query] if cut == "whole" else [p for p in FROZEN.SPLIT.split(query) if p.strip()]
    barred = prof.private + tuple(sorted({n for p in parts for n in FROZEN.strip_negations(p.strip(), prof.negation_domains)[1]}))
    return [[(s, k) for s, k in part if not (barred and k.startswith(barred))] for part in FROZEN.bm25_ranking(router, query, cut)]


FIXED.bm25_ranking = bm25_ranking  # bm25, search, retry_card and variant_scores of this copy now use it


def shows_examples(cards, row):
    """Whether a menu line ends with a phrasing of its own card, the only thing the prompt may call an example."""
    lines = row["menu_text"].splitlines()[1:]
    return any(line.endswith(f'"{intent}")') for path, line in zip(row["menu"], lines, strict=True)
               for intent in cards[Path(path).stem]["intents"])


def menu_prompt(cards, row):
    return FROZEN.PICK if shows_examples(cards, row) else FROZEN.PICK_PLAIN


def frozen_menu_prompt(task, row):
    """The choice ``run_agent`` made, line for line."""
    return FROZEN.PICK if any("(" in line for line in FROZEN.menu_request(task, row)[0]) else FROZEN.PICK_PLAIN


# -- what they change ------------------------------------------------------------------

def name(variant):
    return "{} k={} window={}".format(*variant)


def variants():
    """The 18 variants on the spent requests, where the choice was made: [right, tokens, with extra cards]."""
    books, cards, tasks = FROZEN.LIFE.material("test")
    before, after = (m.variant_scores(cards, tasks, books) for m in (FROZEN, FIXED))
    return {"changed": {name(v): {"frozen": before[v], "corrected": after[v]} for v in before if before[v] != after[v]},
            "chosen": {"frozen": name(FROZEN.choose_variant(before)), "corrected": name(FIXED.choose_variant(after))}}


def new_cases(life):
    """The measured BM25 arms routed again with the correction, then Core against every corrected variant."""
    _, cards, tasks = life
    raw, ids = FROZEN.read(FROZEN.RAW)["results"]["lifecycle"], [t["id"] for t in tasks]
    got = FIXED.run_lifecycle(*life, None)
    arms = [a for a in got if a.startswith("bm25")]
    core = {t["id"]: not FROZEN.judge(t, raw["core dated"][t["id"]], cards) for t in tasks}
    against = {}
    for v in FROZEN.VARIANTS:
        right = {}
        for shelf, mine in FIXED.shelves(*life, None):
            for t in mine:
                result = FIXED.bm25(shelf.router("core", "dated", t), t["query"], shelf.budget(t), v)
                right[t["id"]] = not FROZEN.judge(t, FROZEN.LIFE.observe(shelf, result), cards)
        pair = FROZEN.paired(ids, core, right)
        against[name(v)] = {"right": sum(right.values()), **{k: pair[k] for k in ("wins", "losses", "p_two_sided")}}
    return {"contexts_routed": sum(len(got[a]) for a in arms),
            "contexts_changed": sum(got[a][i] != raw[a][i] for a in arms for i in ids),
            "core_right": sum(core.values()), "core_against_corrected_variants": against}


def retries(life):
    """The card each BM25 retry read, asked again with the correction."""
    rows, checked, changed = FROZEN.read(FROZEN.AGENT)["retries"]["bm25"], 0, []
    for ranker, t, router, first in FIXED.contexts(*life, None):
        for policy in FROZEN.POLICIES if ranker == "bm25" else ():
            row = rows[policy][t["id"]]
            key = FIXED.retry_card(router, ranker, policy, t["query"], first) if "NOT FOUND" in row["first"].upper() else None
            checked += 1
            changed += [f"{policy} {t['id']}"] if key != row["added"] or FROZEN.digest(first.encode()) != row["context"] else []
    return {"checked": checked, "changed": changed}


def prompts(implicit):
    """The prompt each menu got, against the one its structure calls for."""
    books, tasks = implicit
    raw, out = FROZEN.read(FROZEN.RAW)["results"]["implicit"], {}
    for arm in FROZEN.MENUS:
        held = [(t, raw[arm][t["id"]]) for t in tasks if raw[arm][t["id"]]["menu"]]
        out[arm] = {"menus": len(held), "with_examples": sum(shows_examples(books[t["book"]]["cards"], r) for t, r in held),
                    "prompt_changed": [t["id"] for t, r in held if menu_prompt(books[t["book"]]["cards"], r) != frozen_menu_prompt(t, r)]}
    return out


def compute():
    life, implicit = FROZEN.material(), FROZEN.implicit_material()
    return json.loads(json.dumps({"variants": variants(), "new_cases": new_cases(life), "retries": retries(life),
                                  "prompts": prompts(implicit)}))


def unchanged(out):
    """The published choice and conclusions rest on these, all of them."""
    FROZEN.require(set(out["variants"]["chosen"].values()) == {name(FROZEN.CHOSEN)}, "another BM25 variant would be chosen")
    FROZEN.require(out["new_cases"]["contexts_changed"] == 0, "a measured context changes")
    FROZEN.require(not out["retries"]["changed"], "a retry would read another card")
    FROZEN.require(not any(a["prompt_changed"] for a in out["prompts"].values()), "a menu would get another prompt")
    FROZEN.require(all(p["p_two_sided"] >= 0.05 for p in out["new_cases"]["core_against_corrected_variants"].values()),
                   "Core would differ from a corrected variant")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["report", "verify"])
    command = parser.parse_args().command
    FROZEN.require(FROZEN.read(FROZEN.FROZEN)["files"] == FROZEN.hashes(), "frozen inputs changed")
    out = compute()
    if command == "report":
        FROZEN.write_once(RESULT, out)
    FROZEN.require(FROZEN.read(RESULT) == out, "sensitivity.json differs from a new computation")
    unchanged(out)
    files = FROZEN.drift(FROZEN.read(FROZEN.FROZEN)["source"])
    print("engine since the addendum freeze: " + (f"{len(files)} file(s) changed ({', '.join(files)})" if files else "unchanged"))
    anchors = "leaked anchors not checked, the model is missing"
    if FROZEN.backends.e5_available():
        FROZEN.require(not FROZEN.leaks(FROZEN.implicit_material()[1], FROZEN.LIFE.memo(FROZEN.backends.E5())), "leaked anchor")
        anchors = "no leaked anchor, E5 included"
    print(f"Sensitivity OK (same variant chosen, {out['new_cases']['contexts_routed']} contexts, {out['retries']['checked']} "
          f"retry decisions and {sum(a['menus'] for a in out['prompts'].values())} menu prompts unchanged; {anchors})")


if __name__ == "__main__":
    main()
