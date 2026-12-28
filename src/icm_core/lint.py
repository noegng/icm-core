"""Routing linter for ``icm-core doctor --routing`` (read-only).

Findings, each with a fix:

* cards that cannot be reached: no informative label word, trigger, command,
  required phrase or intent;
* cards whose own description does not route back to them;
* lexical collisions (near-identical informative label words between cards),
  semantic collisions (E5 passage vectors almost identical) and intent
  phrasings shared by two cards;
* words that local document frequency marks as transverse (``auto_weak``
  candidates);
* freshness of ``icm.compiled.json``.

Private cards are checked like the others, but their text never appears in a
finding: only their ids, which the owner of the library already knows.
"""

from itertools import combinations

from . import enrich
from .engine import auto_weak_words, protected_words
from .text import WEAK, words

LIST = 8


def _ids(items):
    items = sorted(items)
    more = f" (+{len(items) - LIST})" if len(items) > LIST else ""
    return ", ".join(items[:LIST]) + more


def run(session, finding, warn, info, ok):
    out = []
    db, router, backend = session.open_router()  # no second stage: probes stay local and deterministic
    try:
        docs = router.docs
        cards = {}
        for key, doc in docs.items():
            cards.setdefault(doc["path"], []).append(key)
        # 1. Unreachable cards.
        mute = []
        for path, keys in cards.items():
            first = docs[keys[0]]
            reachable = any(
                (router.labels[k] - WEAK - router.weak[k]) or router.triggers[k] or docs[k].get("command")
                or docs[k].get("required_for") or k in router.intents for k in keys)
            if not reachable:
                mute.append(path)
        out.append(finding("routing", warn if mute else ok,
                           f"{len(mute)} card(s) without any informative label word, trigger, command or intent: "
                           f"{_ids(mute)}" if mute else "Every card has a way to be selected",
                           "Add tags or intents, or run icm-core enrich" if mute else None))
        # 2. Self-route: a card's own description should select it.
        lost = []
        for path, keys in cards.items():
            first = docs[keys[0]]
            if router.triggers[keys[0]] or first.get("command") or keys[0] in router.manual:
                continue
            probe = first.get("description") or first["title"]
            result = router.route(probe, 100000, lambda s: len(s.split()), exclude=())
            if not any(item["id"] in keys or docs[item["id"]]["path"] == path for item in result["selection"]):
                lost.append(path)
        out.append(finding("routing", info if lost else ok,
                           f"{len(lost)} card(s) not selected by their own description: {_ids(lost)}" if lost
                           else "Each card is selected by its own description",
                           "Make the description more specific, or add tags" if lost else None))
        # 3. Collisions.
        informative = {path: set().union(*(router.labels[k] - WEAK - router.weak[k] for k in keys))
                       for path, keys in cards.items()}
        lexical = []
        for a, b in combinations(sorted(informative), 2):
            x, y = informative[a], informative[b]
            if x and y and len(x & y) >= 2 and len(x & y) / len(x | y) >= 0.6:
                lexical.append(f"{a} ~ {b}")
        out.append(finding("routing", warn if lexical else ok,
                           f"{len(lexical)} lexical collision(s): {_ids(lexical)}" if lexical
                           else "No lexical collision between cards",
                           "Differentiate titles or tags, or mark shared words weak" if lexical else None))
        if router.semantic:
            np = router._np
            keys = list(docs)
            sims = router.vecs @ router.vecs.T
            close = sorted({f"{docs[keys[i]]['path']} ~ {docs[keys[j]]['path']}"
                            for i, j in zip(*np.nonzero(np.triu(sims, 1) >= 0.97))
                            if docs[keys[i]]["path"] != docs[keys[j]]["path"]})
            out.append(finding("routing", warn if close else ok,
                               f"{len(close)} semantic collision(s): {_ids(close)}" if close
                               else "No semantic collision between cards",
                               "Merge or differentiate the cards" if close else None))
        shared = {}
        for key, items in router.intents.items():
            for text, *_ in items:
                shared.setdefault(" ".join(sorted(words(text))), set()).add(docs[key]["path"])
        twins = sorted(" | ".join(sorted(paths)) for paths in shared.values() if len(paths) > 1)
        out.append(finding("routing", warn if twins else ok,
                           f"{len(twins)} intent phrasing(s) shared by several cards: {_ids(twins)}" if twins
                           else "No intent phrasing is shared by two cards",
                           "Keep each implicit phrasing on one card" if twins else None))
        # 4. auto_weak candidates (local document frequency), even when the option is off.
        meta = dict(db.execute("SELECT key,value FROM meta"))
        settings = session.profile.auto_weak
        candidates = auto_weak_words(meta.get("label_df"), settings)
        demoted = sorted(w for w in candidates
                         if any(w in router.labels[k] and w not in protected_words(docs[k]) for k in docs))
        state = "on" if settings["enabled"] else "off"
        out.append(finding("routing", info if demoted else ok,
                           f"auto_weak ({state}): {len(demoted)} transverse label word(s): {_ids(demoted)}"
                           if demoted else f"auto_weak ({state}): no transverse label word",
                           None if settings["enabled"] or not demoted else
                           "Optional: [auto_weak] enabled = true in icm.toml, then measure with icm-core eval"))
    finally:
        db.close()
    # 5. Compiled artifact.
    try:
        st = enrich.status(session.library, session.profile.compiled, session.profile.messages["rules_label"],
                           session.profile.private)
    except ValueError as exc:
        out.append(finding("routing", "error", f"{session.profile.compiled} invalid: {exc}",
                           "Fix or delete the file, then icm-core enrich"))
        return out
    if not st["present"]:
        out.append(finding("routing", info, f"No {session.profile.compiled}: metadata are hand-written only",
                           "Optional: icm-core enrich"))
    elif st["stale"] or st["orphans"]:
        out.append(finding("routing", warn, f"{session.profile.compiled}: {len(st['stale'])} stale entr(ies) "
                           f"ignored ({_ids(st['stale'])}), {len(st['orphans'])} orphan(s)",
                           "icm-core enrich, then icm-core index"))
    else:
        out.append(finding("routing", ok, f"{session.profile.compiled} fresh ({st['entries']} entries, "
                           f"{len(st['missing'])} public section(s) without entry)"))
    return out
