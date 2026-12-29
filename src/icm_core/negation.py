"""Extended FR/EN refusals of a domain (opt-in: ``negation = "extended"`` in the profile).

The default forms (``profile.negation_pattern``) only see a negation glued to the domain word:
"not an incident", "hors incident". People also write "ignore the incident rules", "incidents
are not relevant", "plutôt que les incidents". The other way round, "there is no invoice",
"do not lose the invoice" or "what if I forget the invoice" look like refusals and describe
the problem itself: dropping the domain there hides the very rule that is needed.

Each mention of a domain word is judged alone, on folded text without punctuation:

* an instruction refuses it, when it opens the clause and nothing but words such as "rules"
  follows: a refusing verb ("skip", "oublie") or a negated use ("do not load", "ça ne concerne pas");
* a contrast refuses it under the same end condition: "rather than", "au lieu de";
* a plain "not", "without", "pas", "hors" next to it refuses it, unless the words around describe
  an absence ("there is no", "n'a pas de") or a question ("why not", "pourquoi pas");
* a mark after it refuses it: "excluded", "n'est pas concernée".

A refused mention leaves with the words of its refusal, so that they are not searched. The rules
read forms, not meaning: "a refund without invoice" is still taken for a refusal.
"""

import re

from .text import fold

_WINDOW = 200  # characters read on each side of a mention: a refusal stands next to its object
_DET = (r"the|a|an|any|this|that|these|those|all|my|our|your|of|for|in|about|with|to|on|from|by"
        r"|le|la|les|l|un|une|des|du|de|d|aux|au|a|ce|cet|cette|ces|mes|nos|vos|notre|votre|pour|dans|avec|sur|par")
_RULE = (r"rules?|cards?|parts?|sections?|advice|matters?|topics?|side|stuff"
         r"|regles?|fiches?|parties?|conseils?|consignes?|questions?|cote|sujets?")
_POLITE = r"please|also|so|just|surtout|donc|svp|stp|merci|thanks|and|et|here|ici"
_FILL = rf"(?:(?:{_DET}|{_RULE})\s+)*"
_ONE = r"(?:(?!not\b|pas\b|but\b|only\b|que\b)\w+\s+)?"  # one unknown word, e.g. "the opening shift"

_WHO_EN = r"(?:(?:it|this|that|we|you|i|let\s+s|i\s+m|i\s+am|we\s+are|we\s+re)\s+)?"
_NOT_EN = rf"{_WHO_EN}(?:(?:do|does|should|must|will|is|are|s)\s+(?:not|never)|(?:do|does|should|must|wo|is|are)n\s+t|not|never)"
_USE_EN = (r"use|load|include|open|read|apply|touch|need|want|show|add|consider|involve|concern|cover|consult"
           r"|mention|bring(?:\s+in)?|about|related|asking|ask|talking|talk|bother|interested|looking|look")
_WHO_FR = r"(?:(?:ca|cela|ce|c|il|elle|on|je|tu|nous|vous)\s+)?"
_SKIP_EN = r"(?:(?:you|we)\s+(?:can|may|should)\s+|let\s+s\s+)?"
_SKIP_FR = r"(?:(?:on|tu\s+peux|vous\s+pouvez|il\s+faut)\s+)?"
_USE_FR = (r"utilis\w*|charg\w*|inclu\w*|ouvr\w*|lis|lire|lisez|appliqu\w*|touch\w*|veux|veut|voulons|montr\w*"
           r"|ajout\w*|concern\w*|agit|parl\w*|regard\w*|consult\w*|mentionn\w*|tien\w*|tenir|tenez")
_DROP = (r"skip|ignore|disregard|forget(?:\s+about)?|omit|exclude|excluding|ignoring|skipping"
         r"|ignor(?:er|ez|ons)|oubli(?:e|er|ez|ons)|exclu(?:s|re|ez|ant)|omets|omettre|omettez")
_DROP_RULE = r"avoid|drop|evit(?:e|er|ez)|saut(?:e|er|ez)|ecart(?:e|er|ez)"  # also plain actions: need a rule word
_NO_NEED = (r"no\s+need\s+(?:for|to\s+(?:load|open|read|use|show))|nothing\s+(?:on|about)|never\s+mind"
            r"|(?:pas|aucun)\s+besoin\s+d\w*|(?:inutile|pas\s+la\s+peine)\s+d\w*(?:\s+\w+er)?|peu\s+importe|rien\s+sur")
_LEAVE = r"(?:(?:on|we|you|nous|vous)\s+)?(?:leav(?:e|ing)|keep(?:ing)?|laiss(?:e|er|ez|ons)|met(?:s|tre|tez|tons))"
_AWAY = r"out|aside|alone|de\s+cote|tomber|dehors|a\s+part"
_CONTRAST = (r"rather\s+than|instead\s+of|in\s+place\s+of|(?:un|not\s+)related\s+to|nothing\s+to\s+do\s+with"
             r"|no\s+(?:link|relation|connection)\s+(?:to|with)|except(?:\s+for)?|apart\s+from|other\s+than"
             r"|plutot\s+qu\w*|au\s+lieu\s+d\w*|(?:sans|aucun|pas\s+de)\s+(?:aucun\s+)?(?:rapport|lien)\s+avec"
             r"|rien\s+a\s+voir\s+avec|a\s+l\s+(?:exclusion|exception)\s+d\w*|sauf|excepte|hormis"
             r"|(?:without|not)\s+(?:mentioning|including|using|loading|counting)"
             r"|sans\s+(?:parler|compter|inclure|utiliser|charger|mentionner)")
_BARE = r"without|outside(?:\s+of)?|neither|nor|ni|hors(?:\s+contexte)?|en\s+dehors|sans"
_PLAIN = (r"(?:(?:this|it|that)\s+(?:is|s)\s+)?not|(?:(?:this|it|that)\s+)?isn\s+t"
          r"|(?:(?:ce\s+)?n\s+est\s+|ce\s+ne\s+sont\s+|c\s+est\s+)?pas|non|no")


def _before(body):
    """An expression that ends where the domain word starts."""
    return re.compile(rf"\b(?:{body})\s*$")


# (expression, must open the clause, may be followed only by rule words)
_CUES = [(_before(body), opens, closes) for body, opens, closes in (
    (rf"{_NOT_EN}\s+(?:{_USE_EN})\s+{_FILL}{_ONE}{_FILL}", True, True),
    (rf"{_WHO_FR}(?:(?:ne|n)\s+)?(?:s\s+|y\s+|l\s+|les\s+)?(?:{_USE_FR})\s+(?:pas|jamais|plus)\s+(?:compte\s+)?"
     rf"{_FILL}{_ONE}{_FILL}", True, True),
    (rf"(?:{_SKIP_EN}|{_SKIP_FR})(?:{_DROP})\s+{_FILL}{_ONE}{_FILL}", True, True),
    (rf"(?:{_NO_NEED})\s+{_FILL}{_ONE}{_FILL}", True, True),
    (rf"{_LEAVE}\s+(?:{_AWAY})\s+{_FILL}{_ONE}{_FILL}", True, True),
    (rf"(?:{_CONTRAST})\s+{_FILL}{_ONE}{_FILL}", False, True),
)]
_ACTION = _before(rf"(?:{_DROP_RULE})\s+{_FILL}{_ONE}{_FILL}")
_LEAVE_IT = _before(rf"{_LEAVE}\s+{_FILL}")
_GONE = re.compile(rf"^\s*(?:(?:{_RULE})\s+)*(?:{_AWAY})\b(?:\s+(?:of\s+(?:this|it)|here))?")
_NEAR = _before(rf"(?:{_BARE})\s+{_FILL}")
_PLAINLY = _before(rf"(?:{_PLAIN})\s+(?:(?:etre|faire|liee?s?)\s+)?{_FILL}")
_AFTER = re.compile(
    rf"^\s*(?P<rule>(?:(?:{_RULE})\s+)*)(?:(?:is|are|being|est|sont|etant)\s+)?"
    rf"(?:excluded|exclue?s?|exceptee?s?|omitted|left\s+out|out\s+of\s+scope|irrelevant(?:\s+here)?|hors\s+sujet|aside|mise?s?\s+a\s+part"
    rf"|(?:not|(?:is|are)n\s+t)\s+(?:relevant|concerned|involved|wanted)"
    rf"|(?P<need>(?:not|(?:is|are)n\s+t)\s+(?:needed|useful|required))"
    rf"|(?:n|ne)\s+(?:est|sont)\s+pas\s+(?:concerne|pertinent)\w*|ne\s+(?:m\s+interess|s\s+appliqu)\w*\s+pas"
    rf"|(?:do|does)\s+not\s+apply|(?:do|does)n\s+t\s+apply"
    rf"|(?P<besoin>(?:n|ne)\s+(?:est|sont)\s+pas\s+(?:utile|necessaire)\w*))\s*$")
_TRAIL = re.compile(rf"^(?:\s+(?:{_RULE}))+\b")
_OPENS = re.compile(rf"^(?:\s|\b(?:{_POLITE})\b)*$")
_EMPTY = re.compile(rf"^(?:\s|\b(?:{_DET}|{_RULE}|{_POLITE}|it|is|are)\b)*$")
# What turns a plain negation into a description or a question.
_WHY = re.compile(r"\b(?:why|pourquoi)\s+$")
_ABSENCE = re.compile(r"(?:\b(?:there\s+(?:is|are|was|were|s)|(?:is|are|was|were)\s+there|has|have|had|got|y\s+a"
                      r"|n\s+(?:a|ont|avons|avez|avait|ai)|a|ont|avons|ai)|\bne\s+\w+)\s+(?:now\s+|still\s+)?$")
_VERB = re.compile(r"\b(?:ne|n)\s+(?:\w+\s+){1,3}$")  # "ne perds pas les tickets": another verb is negated
_IS = re.compile(r"\b(?!(?:it|this|that|ce|c)\s)\w+\s+(?:is|are|was|were|est|sont)\s+$")  # "the dish is not in the recipe"
_NONE = re.compile(r"^(?:no|pas\s+d\w*)\b")
_QUANTITY = re.compile(r"^(?:not|pas)\s+(?:all|any|tou\w*)\b")
_ARTICLE = re.compile(r"^(?:without|sans)\s+(?:an?|une?)\s")
_COORD = re.compile(rf"^\s*(?:(?:{_RULE})\s+)*(?:or|nor|ou|ni)\s+{_FILL}$")


def targets(terms):
    """The words of a domain, on folded text."""
    return re.compile(r"\b(?:" + "|".join(terms) + r")\b")


def _refusal(norm, start, end):
    """The span to remove when the mention ``norm[start:end]`` is refused, else None."""
    left, right = norm[max(0, start - _WINDOW):start], norm[end:end + _WINDOW]
    base = start - len(left)
    if base:
        left, base = "x " + left, base - 2  # cut text is not the start of the clause
    if end + _WINDOW < len(norm):
        right += " x"
    after = _AFTER.match(right)
    if after and (after["rule"] or not (after["need"] or after["besoin"])):
        return start - len(re.search(rf"(?:\b{_FILL})?$", left).group()), min(end + _WINDOW, len(norm))
    trail = _TRAIL.match(right)
    stop = end + (trail.end() if trail else 0)
    closed = bool(_EMPTY.match(right[stop - end:]))
    leave, gone = _LEAVE_IT.search(left), _GONE.match(right)
    if leave and gone and _OPENS.match(left[:leave.start()]) and _EMPTY.match(right[gone.end():]):
        return base + leave.start(), end + gone.end()
    for pattern, opens, closes in _CUES:
        m = pattern.search(left)
        if m and (not opens or _OPENS.match(left[:m.start()])) and (not closes or closed):
            return base + m.start(), stop
    m = _ACTION.search(left)
    if m and trail and closed and _OPENS.match(left[:m.start()]):
        return base + m.start(), stop
    m = _NEAR.search(left)
    if m:
        # "customers without tickets wait": the words that follow make it a description.
        return None if _ARTICLE.match(m.group()) or not (closed or trail) else (base + m.start(), stop)
    m = _PLAINLY.search(left)
    if not m:
        return None
    before, cue = left[:m.start()], m.group()
    if (_WHY.search(before) or _ABSENCE.search(before) or _QUANTITY.match(cue)
            or _IS.search(before) or cue.startswith("n est") and not _OPENS.match(before)
            or cue.startswith("pas") and _VERB.search(before)
            # "no staff for the opening": an absence, unless only rule words follow.
            or _NONE.match(cue) and not closed):
        return None
    return base + m.start(), stop


def strip(text, domains):
    """Remove the refused mentions. Return (text, set of refused prefixes), like the default forms."""
    chars, origin = [], []
    for idx, ch in enumerate(text):
        for fc in fold(ch):
            chars.append(fc if fc.isalnum() else " ")
            origin.append(idx)
    norm = "".join(chars)
    mentions = sorted((m.start(), m.end(), prefix) for prefix, pattern in domains for m in pattern.finditer(norm))
    spans, refused = [], set()
    # "neither billing nor support": judge the first mention as if the coordinated ones were not there.
    for n, (start, end, prefix) in enumerate(mentions):
        if spans and spans[-1][1] <= start and _COORD.match(norm[spans[-1][1]:start]):
            trail = _TRAIL.match(norm[end:])
            span = spans[-1][1], end + (trail.end() if trail else 0)
        else:
            tail = end
            for later, last, _ in mentions[n + 1:n + 9]:
                if not _COORD.match(norm[tail:later]):
                    break
                tail = last
            span = _refusal(norm if tail == end else norm[:end] + " " * (tail - end) + norm[tail:], start, end)
        if span:
            refused.add(prefix)
            spans.append(span)
    if not spans:
        return text, refused
    out, pos = [], 0
    for start, end in sorted(spans):
        out.append(text[pos:max(pos, origin[start])])
        pos = max(pos, origin[end - 1] + 1)
    out.append(text[pos:])
    cleaned = re.sub(r"\s+", " ", " ".join(out)).strip(" ,;:-—–")
    return ("" if _EMPTY.match(re.sub(r"\W+", " ", fold(cleaned)) + " ") else cleaned), refused
