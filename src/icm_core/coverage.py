"""``icm-core doctor --coverage``: rules that are stale, contradictory, unreachable or cut off.

Read-only. Each finding has a stable ``code`` and the ``items`` concerned (paths, with
a line number when one line is at fault). Private cards are checked too, but only
counted unless ``--private`` is given. A date in the past asks for a check; it is
never taken as proof that a rule is wrong.
"""

import re
from urllib.parse import unquote

from .graph import DECLARED, Library
from .lifecycle import RETIRED, View, retired, today
from .text import fold

OK, INFO, WARN, ERROR = "ok", "info", "warning", "error"
LIST = 8
# Folder names and title marks people use to retire a card by hand.
OLD_FOLDER = {"archive", "archives", "archived", "old", "deprecated", "obsolete", "legacy", "superseded", "anciens"}
OLD_TITLE = re.compile(r"^\W*(?:deprecated|obsolete|superseded|archived|do not use|perime|remplace|abandonne)\b")
# "until 2026-03-01", "valable jusqu'au 2026-03-01": a rule line that names its own end.
ENDS = re.compile(r"\b(?:until|till|through|expires?(?: on)?|ends?(?: on)?|before|no later than|jusqu.?(?:au|a)|"
                  r"expire(?: le)?|avant(?: le)?|au plus tard(?: le)?)\s+(?:the\s+|le\s+)?(\d{4}-\d{2}-\d{2})\b")

CHECKS = (
    # code, state, what is wrong, how to fix it
    ("invalid_field", WARN, "lifecycle field(s) not understood and ignored; the card stays eligible",
     "Use status active, superseded, rejected or archived, YYYY-MM-DD dates and lists of names"),
    ("missing_target", ERROR, "declared reference(s) to a file that does not exist",
     "Fix superseded_by, supersedes or depends_on (paths from the library root)"),
    ("replacement_loop", ERROR, "card(s) replaced by each other in a loop", "Leave one of them active"),
    ("broken_link", WARN, "Markdown link(s) to a missing file", "Fix or remove the link"),
    ("profile_target", ERROR, "icm.toml pin(s) or supplement(s) naming a missing card", "Fix the id in icm.toml"),
    ("profile_retired", WARN, "icm.toml pin(s) or supplement(s) naming a card that is not in force",
     "Point icm.toml at the current card"),
    ("ended_active", WARN, "card(s) marked active whose validity has ended",
     "Extend valid_until after checking the rule, or mark it superseded or archived"),
    ("retired_ahead", WARN, "retired card(s) whose valid_until is still to come",
     "Set valid_until to the last day the rule applied"),
    ("active_in_retired_folder", WARN, "card(s) marked active inside a retired folder: treated as retired",
     "Move the card out, or drop its status"),
    ("never_in_force", WARN, "card(s) whose window and their folder's do not overlap", "Fix valid_from or valid_until"),
    ("no_replacement", INFO, "superseded card(s) without superseded_by", "Name the card that replaced it"),
    ("undated_replacement", INFO, "dated card(s) replaced by a card without valid_from: --as-of returns both",
     "Set valid_from on the new card"),
    ("dead_replacement", WARN, "superseded card(s) whose chain of replacements ends on no rule in force",
     "Name a current card, or mark the card archived"),
    ("one_sided", WARN, "card(s) that another card says it supersedes, but still eligible",
     "Add status: superseded and superseded_by to the old card"),
    ("relies_on_retired", WARN, "current card(s) that rely on or link to a card not in force",
     "Update the reference, or say it is history"),
    ("looks_retired", WARN, "card(s) that look retired by folder or title but are still eligible",
     "Add status: archived to the folder's CONTEXT.md or to the card"),
    ("same_title", WARN, "current cards sharing a title: one may be an old copy",
     "Retire the old one, or give homonyms distinct titles"),
    ("review_due", WARN, "card(s) past their review_by date", "Check the rule, then move review_by"),
    ("past_date_in_rule", INFO, "rule line(s) that name an end date now past", "Check the line; update or retire it"),
    ("rules_cut_off", WARN, "mandatory folder rules without any card in force below: they can no longer be injected",
     "Add a current card, or move the rules up"),
    ("entry_lost", INFO, "command(s) or mandatory phrase(s) held only by cards not in force",
     "Move them to the current card, or accept the loss"),
)


def collect(session, as_of=None):
    """Return (library, view, {code: [items]}). An item starts with the path concerned."""
    lib = Library(session)
    view = View("dated", as_of or today())
    life = {p: lib.lifecycle(p) for p in lib.cards}
    current = {p for p in lib.cards if view.stale(life[p]) is None}
    found = {code: set() for code, *_ in CHECKS}

    for path, own in lib.declared.items():
        found["invalid_field"].update(f"{path} ({name})" for name in own.get("problems", []))
    for edge in lib.edges:
        missing = not lib.exists(edge.target)
        where = f"{edge.source}:{edge.line}" if edge.line else edge.source
        item = f"{where} → {edge.target}"
        stale = edge.target in lib.cards and edge.target not in current
        if edge.kind == "profile":
            if missing or stale:
                found["profile_target" if missing else "profile_retired"].add(item)
        elif missing:
            found["missing_target" if edge.kind in DECLARED else "broken_link"].add(item)
        elif edge.kind in ("depends_on", "link") and stale and (edge.source in current or edge.source in lib.contexts):
            found["relies_on_retired"].add(item)
        elif edge.kind == "supersedes" and edge.target in lib.cards and not retired({"lifecycle": life[edge.target]}):
            if edge.target in current and edge.source in current:
                found["one_sided"].add(f"{edge.target} ← {edge.source}")

    for path, data in life.items():
        status, until = data.get("status"), data.get("valid_until")
        if status == "active" and until and until < view.as_of:
            found["ended_active"].add(f"{path} (valid until {until})")
        if status in RETIRED and until and until >= view.as_of:
            found["retired_ahead"].add(f"{path} (valid until {until})")
        if data.get("overridden"):
            found["active_in_retired_folder"].add(path)
        if data.get("valid_from", "") > data.get("valid_until", "9999-12-31"):
            found["never_in_force"].add(path)
        if status == "superseded":
            end, seen = path, set()
            while end in life and end not in current and end not in seen:
                seen.add(end)
                end = life[end].get("superseded_by", "").partition("#")[0]
            target = data.get("superseded_by", "").partition("#")[0]
            if until and target in life and "valid_from" not in life[target]:
                found["undated_replacement"].add(f"{path} → {target}")
            if not target:
                found["no_replacement"].add(path)
            elif end in seen:
                found["replacement_loop"].add(path)
            elif end in lib.cards or not end:
                if end not in current:
                    found["dead_replacement"].add(path)
        if path in current:
            title = fold(lib.records[lib.cards[path][0]]["title"])
            if OLD_FOLDER & set(fold(path).split("/")[:-1]) or OLD_TITLE.match(title):
                found["looks_retired"].add(path)
            if data.get("review_by", "9999") < view.as_of:
                found["review_due"].add(f"{path} (review by {data['review_by']})")

    titles = {}
    for path in sorted(current):
        titles.setdefault(" ".join(fold(lib.records[lib.cards[path][0]]["title"]).split()), []).append(path)
    found["same_title"].update(" = ".join(paths) for paths in titles.values() if len(paths) > 1)

    for path in [*sorted(current), *lib.contexts]:
        for number, line in lib.lines(path):
            if any(day < view.as_of for day in ENDS.findall(fold(line))):
                found["past_date_in_rule"].add(f"{path}:{number}")

    _entries(lib, current, found)
    return lib, view, {code: sorted(items) for code, items in found.items()}


def _entries(lib, current, found):
    """Mandatory rules, commands and phrases that no card in force can deliver any more."""
    from .library import parse
    from .text import words
    for context in lib.contexts:
        folder = context.removesuffix("CONTEXT.md")
        if parse(lib.root / context, words)["required_for"] and not any(p.startswith(folder) for p in current):
            found["rules_cut_off"].add(context)
    held = {}
    for path in lib.cards:
        doc = lib.records[lib.cards[path][0]]
        aliases = [doc["command"]] if doc["command"] else [t for t in doc["triggers"] if t.startswith("/")]
        for entry in [*aliases, *doc["required_for"]]:
            held.setdefault(fold(entry), []).append(path)
    found["entry_lost"].update(f"{paths[0]} ({entry})" for entry, paths in held.items() if not current & set(paths))


def run(session, as_of=None, include_private=False):
    """Findings in the format of ``doctor``, plus ``code`` and ``items``."""
    lib, view, found = collect(session, as_of)
    out = []

    def add(code, state, text, fix=None, items=()):
        out.append({"area": "coverage", "state": state, "text": text, "fix": fix, "code": code, "items": list(items)})

    counts = {}
    for path in lib.cards:
        status = lib.lifecycle(path).get("status", "undeclared")
        counts[status] = counts.get(status, 0) + 1
    in_force = sum(view.stale(lib.lifecycle(p)) is None for p in lib.cards)
    add("summary", INFO, f"{in_force} of {len(lib.cards)} card(s) in force on {view.as_of}: "
        + ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
        + ("; undeclared cards stay eligible" if "undeclared" in counts else ""))
    if session.profile.lifecycle["selection"] != "dated":
        add("selection", WARN, f"lifecycle.selection = {session.profile.lifecycle['selection']!r}: routing does not "
            "apply everything checked here", 'Set [lifecycle] selection = "dated" in icm.toml')
    clean = 0
    for code, state, text, fix in CHECKS:
        # An item may name several paths: one private path hides the whole item.
        shown = [i for i in found[code] if include_private or not _names_private(i, lib)]
        hidden = len(found[code]) - len(shown)
        if not found[code]:
            clean += 1
            continue
        names = ", ".join(shown[:LIST]) + (f" (+{len(shown) - LIST})" if len(shown) > LIST else "")
        secret = f"{hidden} in private cards" if hidden else ""
        add(code, state, f"{len(found[code])} {text}: {', '.join(filter(None, (names, secret)))}", fix, shown)
    add("clean", OK, f"{clean} of {len(CHECKS)} checks found nothing")
    return out


def _names_private(item, lib):
    """Whether an item shows a private path, as written or percent-encoded.

    Substring match on purpose: hiding one item too many is safer than printing a private
    path. Targets also follow the rule used everywhere else (``lifecycle.is_private``).
    """
    text = f"{fold(item)}\n{fold(unquote(item))}"
    return (any(fold(prefix) in text for prefix in lib.profile.private)
            or any(lib.private(target) for target in item.split(" → ")[1:]))
