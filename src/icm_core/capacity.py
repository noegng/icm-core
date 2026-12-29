"""Does each card fit in the token budget with the rules loaded around it? (read-only)

A card is always returned with the ``CONTEXT.md`` rules of its folders. When those
rules grow, cards stop fitting and routing leaves them out. ``icm-core doctor``
reports it here, before a request comes back empty. Private cards are counted,
never named.
"""

from dataclasses import replace

LIST = 5
SHARE = 0.5  # shared rules above this part of the budget leave little room for cards
AMPLE = 10**9  # a budget that never leaves a card out


def needs(router, count):
    """Yield (id, tokens of its shared rules, fewest tokens that return it)."""
    for key, doc in router.docs.items():
        rules = [f"### {path}\n{text}" for path, text in doc["parents"]]
        # Same unit as Router.route: ranking returns one section, or the whole card when it has triggers.
        refs = [key]
        if router.triggers[key]:
            refs = [r for r in router.by_path[doc["path"]] if r == key or r not in router.examples]
            refs.sort(key=lambda ref: int(ref.rsplit("#", 1)[1]))
        life = doc.get("lifecycle") or {}
        view = replace(router.view, scopes=tuple(life.get("applies_to", ())))  # asked for its own scope: no note
        bodies = [router.docs[ref]["body"] for ref in refs]
        bodies[0] = f"### {doc['path']} · {doc['title']}{view.note(life, router.profile.private)}\n" + bodies[0]
        yield key, count("\n\n".join(rules)) if rules else 0, count("\n\n".join(rules + bodies))


def refused(router, count, budget, skip=()):
    """Cards left out for lack of room when asked by their own command, trigger or required phrase.

    The router answers itself, so folder obligations woken by the phrase and cards sharing it count too.
    """
    private, found, seen = router.profile.private, set(), {}
    for key, doc in router.docs.items():
        path = doc["path"]
        if key in skip or path in found:
            continue
        exclude = () if private and key.startswith(private) else private
        commands = [doc["command"]] if doc.get("command") else []
        phrases = [t for t in doc.get("required_for", []) if not t.startswith("/")]
        for request in dict.fromkeys(commands + list(doc.get("triggers", [])) + phrases):
            if (request, exclude) not in seen:
                result = router.route(request, budget, count, exclude=exclude)
                # A required card that does not fit stops the assembly: those after it are left out unnamed.
                # Only a route with ample room tells which cards the request would have returned.
                stopped = router.msg["required_over_budget"] in result["incertain"]
                ample = router.route(request, AMPLE, count, exclude=exclude) if stopped else {"selection": []}
                seen[request, exclude] = (
                    {router.docs[item["id"]]["path"] for item in result["selection"]},
                    {k.rsplit("#", 1)[0] for k in result["hors_budget"]},
                    router.msg["scope_over_budget"] in result["incertain"],
                    {router.docs[item["id"]]["path"] for item in ample["selection"]})
            served, skipped, rules_alone, expected = seen[request, exclude]
            if path not in served and (path in skipped or rules_alone or path in expected):
                found.add(path)
                break
    return found


def _names(keys, private):
    public = sorted(k for k in keys if not (private and k.startswith(private)))
    hidden = len(keys) - len(public)
    parts = public[:LIST]
    if len(public) > LIST:
        parts.append(f"+{len(public) - LIST} more")
    if hidden:
        parts.append(f"{hidden} private")
    return ", ".join(parts)


def run(session, finding, warn, ok):
    db, router, _ = session.open_router()
    try:
        budget, private = session.profile.budget, session.profile.private
        lost, heavy = [], {}
        for key, shared, total in needs(router, session.count):
            if total > budget:
                lost.append(key)
            if shared > budget * SHARE:
                folder = router.docs[key]["path"].rpartition("/")[0] + "/"
                heavy[folder] = max(shared, heavy.get(folder, 0))
        if not router.docs:  # only the root rules can answer
            row = db.execute("SELECT value FROM meta WHERE key='root_rules'").fetchone()
            root = session.count("### CONTEXT.md\n" + row[0]) if row else 0
            if root > budget * SHARE:
                heavy["/"] = root
        asked = refused(router, session.count, budget, set(lost))
    finally:
        db.close()
    out = []
    if lost:
        out.append(finding("budget", warn, f"{len(lost)} section(s) can never be returned within {budget} tokens: "
                           f"{_names(lost, private)}",
                           "Shorten the card or the CONTEXT.md rules above it, or raise budget in icm.toml"))
    if asked:
        out.append(finding("budget", warn, f"{len(asked)} card(s) left out for lack of room when asked by their own "
                           f"command or phrase: {_names(asked, private)}",
                           "Shorten the card, or the CONTEXT.md rules its phrase loads, or raise budget in icm.toml"))
    if heavy:
        out.append(finding("budget", warn, f"CONTEXT.md rules use up to {max(heavy.values())} of {budget} tokens "
                           f"in {len(heavy)} folder(s): {_names(heavy, private)}",
                           "Move rules that only some requests need from CONTEXT.md into cards"))
    return out or [finding("budget", ok, f"Every section fits in {budget} tokens with its CONTEXT.md rules")]
