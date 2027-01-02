"""Router: pick the few rules a request needs, within a token budget.

Scoring combines a semantic similarity (E5, optional), label overlap, a BM25
lexical score, triggers and dated lessons. Without an encoder the router runs
in lexical mode: every section gets the same base similarity and only the
lexical evidence decides. Library-specific behaviour comes from the profile.

Three later stages run only for a clause that would otherwise end uncertain,
so a clause the deterministic path already routes is never changed:

1. intents: implicit phrasings of a card (front matter ``intents`` or
   ``icm.compiled.json``), compared query-to-query; a pure intent match needs a
   floor, a margin over the closest negative anchor and a margin over the
   next card;
2. the optional fallback stage (``fallback.py``), restricted to public,
   non-negated candidates;
3. the optional menu of candidates (``hint_on_miss``), never loaded.

Eligibility comes before all of this: the router is built only from the cards the
``lifecycle.View`` admits, corpus statistics included, so a retired card cannot
influence a current answer. ``explain`` collects the reasons without changing them.
"""

import json
import re
import sqlite3
import weakref

from . import lifecycle, negation
from .atlas3 import decide as atlas3_decide
from .library import command_index, fold, phrase
from .profile import Profile, ProfileError, certified
from .store import label_df
from .text import SPLIT, WEAK, stems, words

# Base similarity used when no encoder is configured. With it, a section needs
# at least one strong label hit or a BM25 match to clear the 0.81 floor.
LEXICAL_BASE = 0.8
FLOOR = 0.81
WINDOW = 0.028
SOLO_COSINE = 0.885
SOLO_MARGIN = 0.015
LESSON = 0.935
EXPLAINED = 5  # candidates listed per clause by explain

# Intent matching (implicit requests). Fixed on the development split of
# benchmark/implicit before its freeze; never tuned on its test split.
INTENT_COSINE = 0.9       # E5 query-to-query floor
ANCHOR_MARGIN = 0.02      # over the closest negative anchor
INTENT_MARGIN = 0.01      # over the best intent of another card
INTENT_MIN_STEMS = 2      # lexical: shared informative stems
INTENT_DICE = 0.6         # lexical: Dice overlap of clause and intent stems
INTENT_LEAD = 0.2         # lexical: Dice lead over another card
# A weaker match is worth a look, not a load ([intents] menu, opt-in). Fixed on
# the development split of benchmark/causes; never tuned on its test split.
HINT_COSINE = 0.84
HINT_MARGIN = 0.03        # over the closest negative anchor
LESSON_HEADING = re.compile(r"\(\d{4}-\d{2}-\d{2}\)$")  # dated lessons never answer an intent


def strip_negations(text, domains):
    """Remove local negations of each domain. Return (text, set of negated prefixes)."""
    chars, idx_map = [], []
    for idx, ch in enumerate(text):
        for fc in fold(ch):
            chars.append(fc if fc.isalnum() else " ")
            idx_map.append(idx)
    norm = "".join(chars)
    spans, negated = [], set()
    for prefix, pattern in domains:
        found = [(m.start(), m.end()) for m in pattern.finditer(norm)]
        if found:
            negated.add(prefix)
            spans.extend(found)
    if not spans:
        return text, negated
    spans.sort()
    out, pos = [], 0
    for start, end in spans:
        orig_start = idx_map[start]
        orig_end = idx_map[end - 1] + 1
        if orig_start < pos:
            orig_start = pos
        out.append(text[pos:orig_start])
        pos = max(pos, orig_end)
    out.append(text[pos:])
    cleaned = re.sub(r"\s+", " ", "".join(out)).strip(" ,;:-—–")
    return cleaned, negated


def description_lead_only(doc, action):
    """Recover tag evidence even if it duplicates a word of the description."""
    description = doc.get("description", "")
    if not phrase(description).startswith(f" {action} ") or len(words(description)) < 2:
        return False
    # Existing indexes store the concatenated label, not a separate list of tags.
    prefix = " ".join((doc["title"], doc["heading"], description))
    tags = doc["label"].removeprefix(prefix)
    return action not in words(" ".join((doc["title"], doc["heading"], tags, doc["body"])))


def protected_words(doc):
    """Words an author asked for explicitly: tags, triggers and required_for are never demoted."""
    base = words(" ".join([doc["title"], doc["heading"], doc.get("description", "")]))
    tags = words(doc["label"]) - base
    asked = words(" ".join(doc.get("triggers", []) + doc.get("required_for", [])))
    return tags | asked


def auto_weak_words(label_df, settings):
    """Label words spread over too many folders of this library to justify a card alone."""
    if not label_df:
        return frozenset()
    data = json.loads(label_df)
    need = max(settings["min_folders"], -(-int(settings["share"] * 1000) * data["folders"] // 1000))
    return frozenset(w for w, (_, folders) in data["words"].items() if folders >= need)


BLOCKED_NOTICE = "Cannot prepare context. Check the request before acting."


class Router:
    """Routes over the cards ``view`` admits (by default the current ones, as of today).

    ``left_out=True`` builds the complement: a router over the withheld cards only,
    used to tell a caller that a retired card would have answered.
    """

    def __init__(self, db, encode=None, profile=None, fallback=None, view=None, left_out=False,
                 withheld_exclude=()):
        self.db, self.encode, self.fallback = db, encode, fallback
        self.profile = profile or Profile()
        self.view = view or lifecycle.View(self.profile.lifecycle["selection"])
        self.msg = self.profile.messages
        rows = db.execute("SELECT id,data,vector FROM docs ORDER BY id").fetchall()
        self.docs = {k: json.loads(data) for k, data, _ in rows}
        self.withheld = self.view.withheld(self.docs)
        self.terms = db
        if self.withheld or left_out:
            rows = [r for r in rows if (r[0] in self.withheld) == left_out]
            self.docs = {k: self.docs[k] for k, *_ in rows}
            self.terms = self._own_terms()
        # Resolve ranking statistics and command ownership on the full view.
        # Hiding an archived owner must not reassign its alias to another card.
        self.commands, self.manual = command_index(self.docs, self.view)
        if left_out and withheld_exclude:
            rows = [r for r in rows if not r[0].startswith(withheld_exclude)]
            self.docs = {k: self.docs[k] for k, *_ in rows}
            self.commands = {alias: k for alias, k in self.commands.items() if k in self.docs}
            self.manual.intersection_update(self.docs)
        self.semantic = encode is not None
        if self.semantic and rows:
            import numpy as np

            self._np = np
            self.vecs = np.stack([np.frombuffer(v, dtype=np.float32) for _, _, v in rows])
        self.labels = {k: words(r["label"]) for k, r in self.docs.items()}
        self.weak = {k: words(" ".join(r.get("weak", []))) for k, r in self.docs.items()}
        self.triggers = {k: [phrase(t) for t in r.get("triggers", [])] for k, r in self.docs.items()}
        self.required, self.scopes, self.mode_rules = {}, {}, {}
        for key, doc in self.docs.items():
            if left_out and withheld_exclude:
                doc["parents"] = [(p, rules) for p, rules in doc["parents"] if not p.startswith(withheld_exclude)]
            if doc.get("required_for") and key not in self.manual:
                terms = doc["required_for"]
                self.required[key] = [phrase(t) for t in terms if not t.startswith("/")]
                for mode in terms:
                    if mode.startswith("/"):
                        self.mode_rules.setdefault(mode, []).append(key)
            for path, terms in doc.get("scopes", {}).items():
                if left_out and path.startswith(withheld_exclude):
                    continue
                if path not in self.scopes:
                    self.scopes[path] = (dict(doc["parents"])[path], [phrase(t) for t in terms])
        self.examples = {}
        if self.semantic and db.execute("SELECT 1 FROM sqlite_master WHERE name='examples'").fetchone():
            np = self._np
            self.examples = {
                key: np.frombuffer(v, dtype=np.float32)
                for key, v in db.execute("SELECT id,vector FROM examples") if key in self.docs
            }
        # A lesson inherits its card's title and tags: those shared words alone
        # must not load every sibling lesson.
        self.lesson_terms = {
            k: words(self.docs[k]["body"].partition("\n")[2]) for k in self.examples
        }
        self.by_path = {}
        for k, r in self.docs.items():
            self.by_path.setdefault(r["path"], []).append(k)
        meta = dict(db.execute("SELECT key,value FROM meta")) if self._has("meta") else {}
        frequencies = meta.get("label_df")
        if self.terms is not db and self.profile.auto_weak["enabled"]:
            frequencies = json.dumps(label_df(self.docs, self.profile.private))
        self.auto_weak = auto_weak_words(frequencies, self.profile.auto_weak)
        if self.profile.auto_weak["enabled"]:
            for k, doc in self.docs.items():
                self.weak[k] = self.weak[k] | (self.auto_weak & self.labels[k]) - protected_words(doc)
        self.intents = {}
        if self._has("intents"):
            for key, text, vec in db.execute("SELECT id,text,vector FROM intents ORDER BY id,n"):
                if key in self.docs:
                    vector = self._np.frombuffer(vec, dtype=self._np.float32) if self.semantic and vec else None
                    self.intents.setdefault(key, []).append((text, stems(text), vector))
        if self.semantic and any(v is None for items in self.intents.values() for *_, v in items):
            self.intents = {}  # built by another backend: wait for the next index
        self.anchor_vecs = None
        if self.semantic and self._has("anchors"):
            rows = [v for (v,) in db.execute("SELECT vector FROM anchors ORDER BY n") if v]
            if rows:
                self.anchor_vecs = self._np.stack([self._np.frombuffer(v, dtype=self._np.float32) for v in rows])
        self.anchor_stems = [s for s in (stems(a) for a in self.profile.anchors) if s]
        self._public_stats = {}
        self._check_mode_compatibility()

    def _is_select_mode(self):
        return (
            self.fallback is not None
            and getattr(self.fallback, "name", None) == "logistic"
            and getattr(self.fallback, "mode", "fallback") == "select"
        )

    def _check_mode_compatibility(self):
        if self.profile.atlas3 and self._is_select_mode():
            raise ProfileError(
                'atlas3 cannot be combined with fallback.kind = "logistic" and fallback.mode = "select"'
            )

    def _public_stats_for(self, exclude):
        """Cached distributional stats computed strictly over public, admitted sections."""
        key = frozenset(exclude)
        stats = self._public_stats.get(key)
        if stats is None:
            from .learned import PublicCorpusStats

            stats = PublicCorpusStats(self.docs, private_prefixes=tuple(sorted(key)))
            self._public_stats[key] = stats
        return stats

    def _logistic_eligible(self, public_ranked, normalized_part, part_excluded, exclude):
        """Public candidates passing privacy, negation, manual, ambiguity and trigger rules."""
        eligible = []
        for r in public_ranked:
            key = r["id"]
            if exclude and key.startswith(exclude):
                continue
            if part_excluded and key.startswith(part_excluded):
                continue
            if key in self.manual:
                continue
            if any(key.startswith(prefix) and pattern.search(normalized_part)
                   for prefix, pattern in self.profile.ambiguous):
                continue
            if self.triggers[key]:
                matched = [t for t in self.triggers[key] if t in normalized_part]
                if not matched:
                    continue
            eligible.append(r)
        return eligible

    def _has(self, table):
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None

    def _own_terms(self):
        """BM25 statistics of the admitted cards alone, as if the others had never been indexed."""
        terms = sqlite3.connect(":memory:")
        weakref.finalize(self, terms.close)
        terms.execute("CREATE VIRTUAL TABLE terms USING fts5(id UNINDEXED,label,body)")
        terms.executemany("INSERT INTO terms VALUES(?,?,?)",
                          [(k, d["label"], d["body"]) for k, d in self.docs.items()])
        return terms

    # -- scoring -----------------------------------------------------------
    def _bm25(self, q):
        bm_q = q - WEAK
        if not bm_q:
            return {}
        expr = " OR ".join('"' + w + '"' for w in sorted(bm_q))
        matches = self.terms.execute("SELECT id,bm25(terms,0,4,1) FROM terms WHERE terms MATCH ?", (expr,))
        return {k: -v for k, v in matches}

    def _similarities(self, text):
        if not self.semantic:
            return None, [LEXICAL_BASE] * len(self.docs)
        vector = self.encode("query: " + text)
        return vector, self.vecs @ vector

    def _score_docs(self, q, normalized, vector, scores, bm, *, exclude=(), only_prefix=()):
        if exclude and not only_prefix:
            pool_bm = {k: v for k, v in bm.items() if not k.startswith(exclude)}
        else:
            pool_bm = bm
        maximum = max(pool_bm.values(), default=0) + 1e-6
        ranked = []
        for k, similarity in zip(self.docs, scores):
            if only_prefix and not k.startswith(only_prefix):
                continue
            if exclude and k.startswith(exclude):
                continue
            label_hits = self.labels[k] & q
            strong = label_hits - WEAK
            weak = label_hits & WEAK
            bonus = min(0.09, 0.04 * len(strong)) + min(0.015, 0.01 * len(weak)) + 0.05 * pool_bm.get(k, 0) / maximum
            matched_triggers = [t for t in self.triggers[k] if t in normalized]
            if any(words(t) - WEAK for t in matched_triggers):
                bonus += 0.045
                strong = strong | (q & set().union(*(words(t) for t in matched_triggers)) - WEAK)
            learned = float(self.examples[k] @ vector) if k in self.examples else 0
            bonus += min(0.13, max(0, learned - 0.87))
            ranked.append({
                "id": k,
                "score": round(float(similarity) + bonus, 4),
                "cosine": round(float(similarity), 4),
                "indices": sorted(strong),
                "example": round(learned, 4),
            })
        return sorted(ranked, key=lambda r: -r["score"])

    def rank(self, query, *, exclude=()):
        """Rank every section for ``query`` (no filtering, no budget)."""
        q = words(query)
        if not self.docs or not q:
            return []
        vector, scores = self._similarities(query)
        return self._score_docs(q, phrase(query), vector, scores, self._bm25(q), exclude=exclude)

    def _pinned_lessons(self, texts, pinned):
        """Also serve the dated lesson of a pinned card when it answers the request."""
        if not self.semantic:
            return []
        keys = [
            ref for path in dict.fromkeys(self.docs[item["id"]]["path"] for item in pinned)
            for ref in self.by_path[path] if ref in self.examples
        ]
        if not keys:
            return []
        vectors = [self.encode("query: " + t) for t in dict.fromkeys(texts)]
        found = [{"id": k, "example": round(max(float(self.examples[k] @ v) for v in vectors), 4)} for k in keys]
        return sorted((r for r in found if r["example"] >= LESSON), key=lambda r: -r["example"])

    def _filter_part(self, ranked, terms, normalized_part, excluded_prefixes, why=None):
        """Drop the candidates a clause may not select. ``why`` collects each reason (for ``explain``)."""
        filtered = []
        why = {} if why is None else why
        for r in ranked:
            key = r["id"]
            if excluded_prefixes and key.startswith(excluded_prefixes):
                why[key] = "negated domain"
                continue
            if key in self.manual:
                why[key] = "only loaded by its command"
                continue
            # Resolve homonyms only inside the clause that contains them.
            if any(key.startswith(prefix) and pattern.search(normalized_part)
                   for prefix, pattern in self.profile.ambiguous):
                why[key] = "homonym rule of the profile"
                continue
            if self.triggers[key]:
                matched = [t for t in self.triggers[key] if t in normalized_part]
                if not matched or (not any(words(t) - WEAK for t in matched) and not r["indices"]):
                    why[key] = "no trigger phrase"
                    continue
            if key in self.lesson_terms:
                specific = (terms & (self.lesson_terms[key] - self.labels[key])) - WEAK
                if not specific and r["example"] < LESSON:
                    why[key] = "lesson without a specific clue"
                    continue
                r["indices"] = sorted(set(r["indices"]) | specific)
            if (len(r["indices"]) == 1 and r["indices"][0] in self.weak[key]
                    and r["example"] < LESSON and r["cosine"] < SOLO_COSINE):
                why[key] = "single weak clue"
                continue
            filtered.append(r)
        return filtered

    def _question_evidence(self, ranked, normalized, exclude, why):
        """A verb introducing a description is poor evidence for an unrelated object."""
        # Restrict this to ways of asking "how to deal with ...". An action
        # such as deploying can be the very rule the user is looking for.
        match = re.fullmatch(
            r" (?:how (?:do|can|should|could|would) (?:i|we|you) (handle|address|tackle|manage)"
            r"|comment (gerer|aborder|traiter)) (.+) ", normalized
        )
        if not match:
            return ranked
        english, french, obj = match.groups()
        action = english or french
        # Keep a lone cue for an unknown subject. Only yield to a named heading
        # or abstain when the object is just a demonstrative.
        if obj not in {"this", "that", "it", "ca", "cela", "ceci"} and not any(
            r["indices"] and (set(r["indices"]) - {action}) & words(self.docs[r["id"]]["heading"])
            for r in ranked
        ):
            return ranked
        kept = []
        for row in ranked:
            key = row["id"]
            doc = self.docs[key]
            if (row["indices"] == [action] and not self.triggers[key]
                    and not any(path.startswith(exclude) for path, _ in doc["parents"])
                    and description_lead_only(doc, action)):
                why[key] = "question verb only in description"
            else:
                kept.append(row)
        return kept

    def _prefer_headings(self, selected, terms, why):
        """Break shared-label ties within one card, never across clauses."""
        if len(selected) < 2:
            return selected
        specific = set()
        ordinary = {}
        for row in selected:
            key = row["id"]
            doc = self.docs[key]
            if not doc["heading"] or self.triggers[key] or len(self.by_path[doc["path"]]) == 1:
                continue
            group = (doc["path"], tuple(row["indices"]))
            if (words(doc["heading"]) - words(doc["title"])).intersection(row["indices"]):
                specific.add(group)
            elif not terms.intersection(words(doc["body"])):
                # A sibling may spell out an exception or an additional limit.
                ordinary[key] = group
        for key, group in ordinary.items():
            if group in specific:
                why[key] = "shared clues match a sibling heading"
        return [r for r in selected if r["id"] not in why]

    # -- implicit intents ----------------------------------------------------
    def _eligible(self, key, normalized_part, part_excluded, exclude):
        """Private, negated, manual, lesson, ambiguous and trigger-gated cards never qualify."""
        if key in self.manual or key in self.examples or LESSON_HEADING.search(self.docs[key]["heading"]):
            return False
        if (exclude and key.startswith(exclude)) or (part_excluded and key.startswith(part_excluded)):
            return False
        if any(key.startswith(prefix) and pattern.search(normalized_part) for prefix, pattern in self.profile.ambiguous):
            return False
        return not self.triggers[key] or any(t in normalized_part for t in self.triggers[key])

    def _intent_scores(self, part, vector, normalized_part, part_excluded, exclude, min_stems=INTENT_MIN_STEMS):
        """Best phrasing of each eligible card for this clause: [(id, (value, phrasing))], best first."""
        keys = [k for k in self.intents if self._eligible(k, normalized_part, part_excluded, exclude)]
        q = stems(part)
        best = {}
        for k in keys:
            for text, istems, ivec in self.intents[k]:
                if self.semantic:
                    value = float(ivec @ vector)
                else:
                    hits = q & istems
                    if len(hits) < min_stems:
                        continue
                    value = 2 * len(hits) / (len(q) + len(istems))
                if value > best.get(k, (-1.0,))[0]:
                    best[k] = (value, text)
        return sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))

    def _anchor(self, part, vector):
        """How close the clause is to the generic phrasings no card should answer."""
        if self.semantic:
            return float((self.anchor_vecs @ vector).max()) if self.anchor_vecs is not None else -1.0
        q = stems(part)
        return max((2 * len(q & a) / (len(q) + len(a)) for a in self.anchor_stems if q | a), default=0.0)

    def _weak_intents(self, part, vector, normalized_part, part_excluded, exclude):
        """{card: plausible phrasing}, one card per path, best first: worth a look, not a load."""
        scores = self._intent_scores(part, vector, normalized_part, part_excluded, exclude, 1)
        anchor, out = self._anchor(part, vector), {}
        for key, (value, text) in scores:
            if self.semantic:
                if value < HINT_COSINE or value - anchor < HINT_MARGIN:
                    continue
            elif value <= anchor or not (words(part) & words(text)) - WEAK:
                continue
            out.setdefault(self.docs[key]["path"], (key, text))
        return dict(out.values())

    def _intent_hit(self, part, key, value, text):
        return {
            "id": key, "score": round(value, 4), "cosine": round(value, 4) if self.semantic else 0.0,
            "indices": sorted(words(text) & words(part)), "example": 0.0, "via": "intent", "intent": text,
            "bundle": self.docs[key].get("intent_scope") == "card",
        }

    def _intent_match(self, part, vector, normalized_part, part_excluded, exclude):
        ranked = self._intent_scores(part, vector, normalized_part, part_excluded, exclude)
        if not ranked:
            return None
        q = stems(part)
        key, (value, text) = ranked[0]
        path = self.docs[key]["path"]
        second = max((v for k, (v, _) in ranked[1:] if self.docs[k]["path"] != path), default=None)
        if self.semantic:
            anchor = self._anchor(part, vector)
            if value < INTENT_COSINE or value - anchor < ANCHOR_MARGIN:
                return None
            if second is not None and value - second < INTENT_MARGIN:
                return None
        else:
            if value < INTENT_DICE:
                return None
            if second is not None and value - second < INTENT_LEAD:
                return None
            if any(2 * len(q & a) / (len(q) + len(a)) >= value for a in self.anchor_stems):
                return None
        return self._intent_hit(part, key, value, text)

    def _evidence(self, ranked):
        """Ranked public candidates with some evidence (lexical mode: above the flat base)."""
        if self.semantic:
            return [r for r in ranked if r["score"] >= FLOOR]
        return [r for r in ranked if r["score"] > LEXICAL_BASE]

    def _hints(self, miss, size, taken):
        """Cards to list for a missed clause. Plausible phrasings alternate with the rule texts, one card per path."""
        listed = [r["id"] for r in miss["candidates"][:size] if r["id"] not in taken]
        if not miss["intents"]:
            return listed
        out = {}
        phrased = [k for k in list(miss["intents"])[:size] if k not in taken]
        for n in range(size):
            for source in (phrased, listed):
                if n < len(source):
                    out.setdefault(self.docs[source[n]]["path"], source[n])
        return list(out.values())[:size]

    def _menu(self, ids, room, count, phrasings):
        lines, kept = [self.msg["hint_header"]], []
        for k in ids:
            doc = self.docs[k]
            line = f"- {k} — {doc.get('description') or doc['title']}"
            if k in phrasings:
                line += f' ({self.msg["hint_phrasing"]} "{phrasings[k]}")'
            if count("\n".join(lines + [line])) > room:
                break
            lines.append(line)
            kept.append({"id": k, "description": doc.get("description") or doc["title"]})
        return kept, ("\n".join(lines) if kept else "")

    # -- routing -----------------------------------------------------------
    def _visible_commands(self, exclude):
        """Command aliases whose card is not under an excluded (private) prefix."""
        return {alias: key for alias, key in self.commands.items()
                if not key.startswith(exclude)}

    def _public_aliases(self, exclude):
        """Visible public card titles only, keyed by card path."""
        hidden = tuple(dict.fromkeys((*exclude, *self.profile.private)))
        aliases = {}
        for key, doc in self.docs.items():
            if key in self.manual or (hidden and key.startswith(hidden)):
                continue
            path = doc["path"]
            if path in aliases:
                continue
            title = doc.get("title", "").strip()
            if title:
                aliases[path] = (title,)
        return aliases

    def help(self, topic, budget, count, exclude=()):
        commands = self._visible_commands(exclude)
        descriptions = {"/help": self.msg["help_help"]}
        for alias, key in sorted(commands.items()):
            doc = self.docs[key]
            descriptions[alias] = doc.get("description") or doc["title"]
        descriptions["/quit"] = self.msg["help_quit"]
        lines = [self.msg["help_header"]]
        if topic:
            alias = "/" + topic.lstrip("/")
            if alias in descriptions:
                descriptions = {alias: descriptions[alias]}
                if alias in commands:
                    lines.append(self.msg["help_card"] + self.docs[commands[alias]]["path"])
            else:
                lines.append(self.msg["help_unknown"])
        header = lines.copy()
        lines.extend(f"{name} — {desc}" for name, desc in descriptions.items())
        text = "\n".join(lines)
        tokens = count(text)
        brief = self.profile.compact.get("help")
        if tokens > budget and brief and len(descriptions) > 1:
            short = "\n".join([*header, brief, " ".join(descriptions)])
            cost = count(short)
            if cost <= budget:
                return {"tokens": cost, "budget": budget, "selection": [], "incertain": [],
                        "hors_budget": [], "contexte": short, "compact": ["/help"]}
        fits = tokens <= budget
        return {
            "tokens": tokens if fits else 0, "budget": budget, "selection": [],
            "incertain": [], "hors_budget": [] if fits else ["/help"],
            "contexte": text if fits else "",
        }

    def _scope_active(self, prefix, positive_full, exclude):
        return any(
            path.startswith(prefix) and not path.startswith(exclude) and any(t in positive_full for t in phrases)
            for path, (_, phrases) in self.scopes.items()
        )

    @staticmethod
    def _reason(r, verdict):
        return {"id": r["id"], "score": r["score"], "similarity": r["cosine"], "clues": r["indices"], "verdict": verdict}

    def _explain(self, part, negated, public_ranked, why, selected):
        """The reasons behind one ranked clause, for its best public candidates."""
        chosen = {r["id"] for r in selected}
        best = next((r["score"] for r in public_ranked if r["id"] not in why), 0)
        rows = []
        for r in public_ranked[:EXPLAINED] + [r for r in public_ranked[EXPLAINED:] if r["id"] in chosen]:
            if r["id"] in chosen:
                verdict = "selected"
            elif r["id"] in why:
                verdict = why[r["id"]]
            elif not r["indices"] and r["example"] < LESSON:
                verdict = "no strong clue"
            elif r["score"] < FLOOR:
                verdict = "below the floor"
            else:
                verdict = "too far behind the best" if r["score"] < best - WINDOW else "not selected"
            rows.append(self._reason(r, verdict))
        how = selected[0].get("via", "rank") if selected else "none"
        return {"clause": part, "negated": sorted(negated), "how": how, "candidates": rows}

    def _explain_logistic(self, part, negated, public_ranked, why, selected, log_scores, threshold):
        """Explain one clause scored by the logistic stage in ``mode = 'select'``."""
        by_id = {r["id"]: r for r in public_ranked}
        chosen = {r["id"] for r in selected}
        ordered = sorted(log_scores.items(), key=lambda kv: (-kv[1], kv[0]))
        picked_ids = [k for k, _ in ordered[:EXPLAINED]]
        for k in chosen:
            if k not in picked_ids:
                picked_ids.append(k)
        rows = []
        for k in picked_ids:
            r = by_id[k]
            prob = log_scores[k]
            if k in chosen:
                verdict = "selected"
            elif prob < threshold:
                verdict = "below threshold"
            else:
                verdict = "not selected"
            rows.append({
                "id": k, "score": prob, "similarity": r["cosine"], "clues": r["indices"], "verdict": verdict,
            })
        seen = set(picked_ids)
        for r in public_ranked[:EXPLAINED]:
            k = r["id"]
            if k not in seen and k not in log_scores and k in why:
                rows.append(self._reason(r, why[k]))
                seen.add(k)
        how = selected[0].get("via", "fallback") if selected else "none"
        return {"clause": part, "negated": sorted(negated), "how": how, "candidates": rows}

    @staticmethod
    def _blocked(budget, explain):
        """One public outcome, independent of the unavailable dependency."""
        if explain is not None:
            explain.clear()
        return {
            "blocked": True, "tokens": 0, "budget": budget, "selection": [], "contexte": "",
            "incertain": [BLOCKED_NOTICE], "hors_budget": [],
        }

    def route(self, query, budget, count, *, exclude=(), explain=None, include_sources=False):
        """Return the context for ``query``. ``exclude`` lists private prefixes.

        ``explain``, a list, receives one entry per clause. It never holds a private card.
        ``include_sources`` preserves the final block boundaries for local previews.
        """
        prof = self.profile
        self._check_mode_compatibility()
        commands = self._visible_commands(exclude)
        head, *rest = query.split(maxsplit=1) or [""]
        for prefix, restrict in prof.command_namespaces:
            if head.startswith(prefix):
                alias = "/" + head[len(prefix):]
                if not commands.get(alias, "").startswith(restrict):
                    return self.help(head, budget, count, exclude)
                head = alias
                break
        if head == "/help":
            return self.help(rest[0].strip() if rest else "", budget, count, exclude)
        command = commands.get(head)
        if not command and re.fullmatch(r"/[a-zA-Z0-9_-]+", head):
            return self.help(head, budget, count, exclude)
        if command:
            query = rest[0] if rest else ""
        normalized = re.sub(r"[^a-zà-ÿ]+", " ", query.casefold()).strip()
        if not command and normalized in prof.continuations:
            return {
                "tokens": 0, "budget": budget, "selection": [],
                "incertain": [self.msg["resume_context"]], "hors_budget": [], "contexte": "",
            }
        if prof.status_query and normalized in prof.status_phrases:
            query = prof.status_query
        atlas_query = query
        domains = prof.negation_domains
        negatable = prof.negated_prefixes
        strip = negation.strip if prof.negation == "extended" else strip_negations
        titles = {}
        if not self.semantic and negation.has_quotes(query):
            for path, (title,) in self._public_aliases(exclude).items():
                titles.setdefault(" ".join(fold(title).split()), set()).add(path + "#")
        if not self.semantic and (titles or domains):
            parts = negation.lexical_parts(query, titles, prof.negation_targets)
        else:
            parts = ((raw.strip(), None) for raw in SPLIT.split(query) if raw.strip())
        cleaned_parts, any_neg, unscoped = [], set(), set()
        for raw, scoped in parts:
            cleaned, negated = scoped if scoped is not None else (raw, set())
            # The positive remainder of a contrast can contain a separate
            # profile exclusion. A protected reference has no removal to parse.
            if scoped is None or (negated and cleaned):
                cleaned, ordinary = strip(cleaned, domains)
                unscoped.update(ordinary)
                negated = negated | ordinary
            any_neg |= negated
            if cleaned.strip() or scoped:
                cleaned_parts.append((raw, cleaned.strip(), negated))
        # Domain obligations come before ranking and the card budget. A local
        # negation must not disable a domain that is really active, nor a command.
        positive_full = phrase(" ".join(p for _, p, _ in cleaned_parts))
        # A later match can stand on its own evidence. A weak suggestion or
        # fallback must not reintroduce a declined title on an unrelated miss.
        declined = tuple(prefix for name, keys in titles.items() for prefix in keys & any_neg
                         if phrase(name) not in positive_full)
        active = {prefix: self._scope_active(prefix, positive_full, exclude) for prefix in negatable}
        global_excluded = {
            prefix for prefix in negatable
            if prefix in any_neg and not active[prefix] and not (command and command.startswith(prefix))
        }
        # Match the positive request before applying access restrictions.
        # A matching scope is active even when the caller cannot read it.
        blocks = {}
        for path, (rules, phrases) in self.scopes.items():
            if not any(t in positive_full for t in phrases):
                continue
            if path.startswith(exclude):
                return self._blocked(budget, explain)
            blocks[path] = f"### {path}\n{rules}"
        forms = prof.compact.get("forms", {})
        refusal = None
        if blocks and count("\n\n".join(blocks.values())) > budget:
            refusal = {
                "tokens": 0, "budget": budget, "selection": [], "contexte": "",
                "incertain": [self.msg["scope_over_budget"]], "hors_budget": list(blocks),
            }
            if not forms or self.semantic or self.fallback is not None:
                return refusal
        groups, uncertain, misses, trace = [], [], [], []
        select_mode = self._is_select_mode()
        private_blocked = False
        excluded_candidates, positive_candidates = set(), set()
        if query.strip() and not command and not any(p for _, p, _ in cleaned_parts):
            uncertain.append(query.strip())
        for raw, part, part_neg in cleaned_parts:
            if not part:
                if explain is not None:
                    visible = sorted(p for p in part_neg if not p.startswith(exclude))
                    explain.append({"clause": raw, "negated": visible, "how": "none", "candidates": []})
                continue
            normalized_part = phrase(part)
            required = [key for key, phrases in self.required.items() if any(t in normalized_part for t in phrases)]
            # A directive can coexist with a separate request about the same
            # subject. A profile-wide exclusion ("incident rules excluded") still wins.
            blocked = part_neg | global_excluded
            requested = {p for p, pattern in prof.negation_targets
                         if p in blocked and p not in unscoped
                         and ((p not in part_neg and pattern.search(normalized_part))
                              or any(k.startswith(p) for k in required))}
            part_excluded = tuple(sorted(blocked - requested))
            if explain is not None:
                visible = [p for p in part_excluded if not p.startswith(exclude)]
            all_pinned = [key for key in required if not key.startswith(part_excluded)]
            if any(key.startswith(exclude) for key in all_pinned):
                return self._blocked(budget, explain)
            pinned = [{"id": key, "required": True} for key in all_pinned]
            for rule in prof.scoped_pins:
                pin, scope = rule["pin"], rule["scope"]
                if scope.startswith(part_excluded):
                    continue
                if pin not in self.docs or not self._scope_active(scope, positive_full, exclude):
                    continue
                strong = rule["pattern"].search(normalized_part)
                weak = rule["weak_pattern"] and rule["weak_pattern"].search(normalized_part)
                if not (strong or weak):
                    continue
                if pin.startswith(exclude):
                    return self._blocked(budget, explain)
                entry = {"id": pin, "required": True}
                if rule["weak_pattern"] is None:
                    pinned.append(entry)
                elif not strong and not pinned:
                    # Keep the specialised ranking for the rest of the clause.
                    groups.append([entry])
                elif pin not in all_pinned:
                    pinned.append(entry)
            if pinned:
                (excluded_candidates if part_excluded else positive_candidates).update(i["id"] for i in pinned)
                if explain is not None:
                    explain.append({"clause": part, "negated": visible, "how": "required",
                                    "candidates": [{"id": i["id"], "verdict": "selected"} for i in pinned]})
                groups.append(pinned + self._pinned_lessons((part, query), pinned))
                continue
            terms = words(part)
            if not self.docs or not terms:
                if explain is not None:
                    explain.append({"clause": part, "negated": visible, "how": "none", "candidates": []})
                uncertain.append(part)
                continue
            bm = self._bm25(terms)
            vector, scores = self._similarities(part)
            # Leave private cards out BEFORE computing the best public score.
            public_ranked = self._score_docs(terms, normalized_part, vector, scores, bm, exclude=exclude)
            why = {}
            ranked = self._filter_part(public_ranked, terms, normalized_part, part_excluded, why)
            lexical = not self.semantic and not select_mode
            original_best = ranked[0] if lexical and ranked else None
            if lexical:
                ranked = self._question_evidence(ranked, normalized_part, exclude, why)
            selected, weak = [], {}
            if ranked:
                best = ranked[0]["score"]
                if ranked[0]["indices"] or ranked[0]["example"] >= LESSON:
                    selected = [
                        r for r in ranked
                        if r["score"] >= best - WINDOW and (r["indices"] or r["example"] >= LESSON) and r["score"] >= FLOOR
                    ]
                else:
                    best_path = self.docs[ranked[0]["id"]]["path"]
                    second_cos = max(
                        (r["cosine"] for r in ranked[1:] if self.docs[r["id"]]["path"] != best_path),
                        default=0.0,
                    )
                    if ranked[0]["cosine"] >= SOLO_COSINE and (ranked[0]["cosine"] - second_cos) >= SOLO_MARGIN:
                        selected = [ranked[0]]
            # Only a clause with no selection at all: an E5 solo or lesson choice stays as it is.
            if not select_mode and not selected and self.intents:
                hit = self._intent_match(part, vector, normalized_part, part_excluded, exclude)
                if hit:
                    selected = [hit]
                elif prof.intents["menu"]:
                    weak = self._weak_intents(part, vector, normalized_part, part_excluded, exclude)
            part_blocked = False
            if exclude:
                priv_ranked = self._score_docs(terms, normalized_part, vector, scores, bm, only_prefix=exclude)
                priv = self._filter_part(priv_ranked, terms, normalized_part, part_excluded)
                priv_sel = [r for r in priv if (r["indices"] or r["example"] >= LESSON) and r["score"] >= FLOOR]
                # Refining a public match must not reveal a new private hint.
                best_public = selected[0] if selected else None
                if original_best and original_best["indices"] and original_best["score"] >= FLOOR:
                    best_public = original_best
                if priv_sel and (not best_public or best_public.get("via") == "intent"
                                 or priv_sel[0]["score"] > best_public["score"]):
                    private_blocked = part_blocked = True
            if lexical:
                selected = self._prefer_headings(selected, terms, why)
            log_scores = None
            if select_mode:
                if part_blocked:
                    selected = []
                else:
                    # In select mode the model sees the whole public corpus.
                    # A declined title needs independent lexical evidence here too.
                    selector_excluded = part_excluded + tuple(
                        prefix for prefix in declined if not any(r["id"].startswith(prefix) for r in selected)
                    )
                    eligible = self._logistic_eligible(public_ranked, normalized_part, selector_excluded, exclude)
                    eligible_by_id = {r["id"]: r for r in eligible}
                    payload = [{**self.docs[r["id"]], "id": r["id"]} for r in eligible]
                    if explain is not None:
                        log_scores = {}
                        raw_selected, status = self.fallback.select(
                            part,
                            payload,
                            corpus_stats=self._public_stats_for(exclude),
                            details=log_scores,
                        )
                    else:
                        raw_selected, status = self.fallback.select(
                            part,
                            payload,
                            corpus_stats=self._public_stats_for(exclude),
                        )
                    # Defense-in-depth post-filter against any unexpected selector output.
                    selected = [
                        {**eligible_by_id[item["id"]], "score": item["score"], "via": "fallback"}
                        for item in raw_selected
                        if item["id"] in eligible_by_id
                        and not (exclude and item["id"].startswith(exclude))
                        and not item["id"].startswith(selector_excluded)
                    ]
                    trace_status = "error" if (raw_selected and not selected) else status
                    entry = {"clause": part, "status": trace_status, "choice": selected[0]["id"] if selected else None}
                    if len(selected) > 1:
                        entry["choices"] = [r["id"] for r in selected]
                    trace.append(entry)
                    if not selected and self.intents and prof.intents["menu"]:
                        weak = self._weak_intents(part, vector, normalized_part, part_excluded, exclude)
            if explain is not None:
                if select_mode and log_scores is not None:
                    explain.append(self._explain_logistic(
                        part, visible, public_ranked, why, selected, log_scores,
                        getattr(self.fallback, "prob_threshold", 0.0),
                    ))
                else:
                    explain.append(self._explain(part, visible, public_ranked, why, selected))
            if select_mode:
                if not selected:
                    uncertain.append(part)
                    if not part_blocked:
                        misses.append({"part": part, "selected": selected, "excluded": bool(part_excluded),
                                       "intents": weak,
                                       "candidates": [r for r in self._evidence(ranked)
                                                      if self._eligible(r["id"], normalized_part, part_excluded, exclude)]})
                elif part_excluded:
                    excluded_candidates.update(r["id"] for r in selected)
                else:
                    positive_candidates.update(r["id"] for r in selected)
            elif not selected or (not selected[0]["indices"] and selected[0].get("via") != "intent"):
                uncertain.append(part)
                if not part_blocked and not selected:
                    misses.append({"part": part, "selected": selected, "excluded": bool(part_excluded),
                                   "intents": weak,
                                   "candidates": [r for r in self._evidence(ranked)
                                                  if self._eligible(r["id"], normalized_part, part_excluded, exclude)]})
            elif part_excluded:
                excluded_candidates.update(r["id"] for r in selected)
            else:
                positive_candidates.update(r["id"] for r in selected)
            groups.append(selected)
            if misses and misses[-1]["selected"] is selected:
                if declined:
                    miss = misses[-1]
                    miss["candidates"] = [r for r in miss["candidates"] if not r["id"].startswith(declined)]
                    miss["intents"] = {k: v for k, v in miss["intents"].items() if not k.startswith(declined)}
                misses[-1]["group"] = len(groups) - 1
                misses[-1]["explain"] = explain[-1] if explain is not None else {"candidates": []}
        atlas_rejected = set()
        atlas_rejected_paths = set()
        if prof.atlas3 and not self.semantic:
            first_by_id = {}
            if command:
                first_by_id[command] = {"id": command, "command": head, "indices": [head]}
            for i in range(max(map(len, groups), default=0)):
                for group in groups:
                    if i < len(group):
                        first_by_id.setdefault(group[i]["id"], group[i])
            ordinary = {
                k: r for k, r in first_by_id.items()
                if not ("command" in r or r.get("required") or r.get("via"))
                and not (prof.private and k.startswith(prof.private))
            }
            if ordinary:
                card_scores = {}
                for k, r in ordinary.items():
                    path = self.docs[k]["path"]
                    score = float(r["score"])
                    if path not in card_scores or score > card_scores[path]:
                        card_scores[path] = score
                decision = atlas3_decide(
                    atlas_query,
                    list(card_scores.items()),
                    public_aliases=self._public_aliases(exclude),
                    floor=FLOOR,
                    window=WINDOW,
                    apply_window=False,
                )
                allowed_paths = set(decision.selected)
                atlas_rejected = {k for k in ordinary if self.docs[k]["path"] not in allowed_paths}
                if atlas_rejected:
                    atlas_rejected_paths = {self.docs[k]["path"] for k in atlas_rejected}
                    for clause in explain or ():
                        if clause["how"] != "rank":
                            continue
                        for row in clause["candidates"]:
                            if row["verdict"] == "selected" and row["id"] in atlas_rejected:
                                row["verdict"] = "rejected by atlas3"
                        if not any(row["verdict"] == "selected" for row in clause["candidates"]):
                            clause["how"] = "none"
        if self.fallback is not None and not select_mode:
            stats = self._public_stats_for(exclude) if getattr(self.fallback, "name", None) == "logistic" else None
            for miss in misses:
                pool = [
                    r for r in miss["candidates"]
                    if not atlas_rejected_paths or self.docs[r["id"]]["path"] not in atlas_rejected_paths
                ][: self.profile.fallback["top_k"]]
                if not pool:
                    continue
                payload = [{**self.docs[r["id"]], "id": r["id"]} for r in pool]
                if stats is not None:
                    choice, status = self.fallback.choose(miss["part"], payload, corpus_stats=stats)
                else:
                    choice, status = self.fallback.choose(miss["part"], payload)
                trace.append({"clause": miss["part"], "status": status, "choice": choice})
                if choice is None:
                    continue
                entry = next(r for r in pool if r["id"] == choice)
                groups[miss["group"]] = [{**entry, "via": "fallback"}]
                uncertain.remove(miss["part"])
                miss["resolved"] = True
                miss["explain"]["how"] = "fallback"
                rows = miss["explain"]["candidates"]
                if all(row["id"] != choice for row in rows):  # chosen beyond the candidates listed
                    rows.append(self._reason(entry, "selected"))
                for row in rows:
                    if row["id"] == choice:
                        row["verdict"] = "selected"
                (excluded_candidates if miss["excluded"] else positive_candidates).add(choice)
        if private_blocked:
            uncertain.append(self.msg["private_note"])
        candidates = {}
        if command:
            candidates[command] = {"id": command, "command": head, "indices": [head]}
        for i in range(max(map(len, groups), default=0)):
            for group in groups:
                if i < len(group):
                    candidates.setdefault(group[i]["id"], group[i])
        if atlas_rejected:
            candidates = {k: r for k, r in candidates.items() if k not in atlas_rejected}
        # Atlas may discard the ranked occurrence of a separately required mode.
        # Check its active dependencies without changing the public selection.
        required_ids = {r["id"] for group in groups for r in group if r.get("required")}
        mandatory = required_ids.copy()
        # A domain card completes a mode only when its scope is active.
        supplements = {}
        for mode, keys in self.mode_rules.items():
            mode_key = self.commands.get(mode)
            if mode_key not in candidates and mode_key not in required_ids:
                continue
            for key in keys:
                if (
                    negatable and key.startswith(negatable)
                    and mode_key in excluded_candidates
                    and mode_key not in positive_candidates
                    and mode_key != command
                ):
                    continue
                if any(path in blocks for path in self.docs[key]["scopes"]):
                    mandatory.add(key)
                    if mode_key in candidates:
                        supplements[key] = {"id": key, "required": True}
        # A supplement completes the task without pushing its ranking out.
        for sid, commands in prof.supplements:
            if sid != command and sid in self.docs and (
                head in commands or any(t.strip() and t in positive_full for t in self.triggers[sid])
            ):
                candidates.pop(sid, None)
                supplements[sid] = {"id": sid, "required": True}
        if supplements:
            candidates = ({command: candidates[command]} if command else {}) | supplements | candidates

        # Access applies to every obligation, even when ranking kept a different
        # first match or an earlier card exhausts the budget. Preserve ranking.
        mandatory.update(supplements)
        mandatory.update(k for k, r in candidates.items() if r.get("required") or "command" in r)
        if exclude:
            for key in mandatory:
                doc = self.docs[key]
                if (key.startswith(exclude)
                        or any(path.startswith(exclude) for path, _ in doc["parents"])
                        or any(ref.startswith(exclude) for ref in self.by_path[doc["path"]]
                               if ref not in self.examples)):
                    return self._blocked(budget, explain)
        # A ranked occurrence can precede its directive. Keep its ranking
        # evidence, but bundle the same required sections on every attempt.
        if prof.compact:
            for key, row in candidates.items():
                if key in mandatory and "command" not in row:
                    candidates[key] = {**row, "required": True}
        scopes = blocks
        initial = uncertain

        def shorten(parts, key, ids):
            form = forms.get(key)
            if not form:
                return
            body = self.docs[key]["body"] if key in self.docs else parts[key].split("\n", 1)[1]
            if body and certified(form, key, body):
                parts[key] = parts[key][:-len(body)] + form["text"]
                ids.add(key)

        def render(parts, ids):
            prefix = f"[{prof.compact['label']}]\n\n" if ids else ""
            return prefix + "\n\n".join(parts.values())

        def allocate(order, *, compact=False):
            blocks, uncertain, reduced = scopes.copy(), initial.copy(), set()
            if compact:
                for key in blocks:
                    shorten(blocks, key, reduced)
            chosen, skipped = [], []
            for k in order:
                r = candidates[k]
                if k.startswith(exclude):
                    if self.msg["private_note"] not in uncertain:
                        uncertain.append(self.msg["private_note"])
                    continue
                doc = self.docs[k]
                if k in blocks:
                    continue
                trial = blocks.copy()
                for path, rules in doc["parents"]:
                    trial.setdefault(path, f"### {path}\n{rules}")
                # For targeted cards, never separate a finding from its limits and sources.
                bundle = [k]
                if self.triggers[k] or "command" in r or r.get("required") or r.get("bundle"):
                    bundle = [ref for ref in self.by_path[doc["path"]]
                              if ref == k or (ref not in self.examples and (
                                  "command" in r or r.get("required") or doc["path"] not in atlas_rejected_paths))]
                # Optional cards need their dependencies only if allocation reaches them.
                if exclude and (any(path.startswith(exclude) for path, _ in doc["parents"])
                                or any(ref.startswith(exclude) for ref in bundle)):
                    return None
                life = doc.get("lifecycle")
                heading = f"### {doc['path']} · {doc['title']}{self.view.note(life, exclude)}\n"
                for ref in sorted(bundle, key=lambda x: int(x.rsplit("#", 1)[1])):
                    if ref not in trial:
                        trial[ref] = heading + self.docs[ref]["body"]
                    heading = ""
                trial_ids = reduced.copy()
                if compact and k in mandatory:
                    for key in trial.keys() - blocks.keys():
                        shorten(trial, key, trial_ids)
                if count(render(trial, trial_ids)) > budget:
                    skipped.append(k)
                    if r.get("required") or "command" in r:
                        uncertain.append(self.msg["required_over_budget"])
                        break
                    continue
                blocks, reduced = trial, trial_ids
                chosen.append({**{k: v for k, v in r.items() if k != "bundle"}, "sections": bundle})
                if life and self.view.selection != "off":
                    chosen[-1]["lifecycle"] = lifecycle.public(life, self.view, exclude)
            return blocks, chosen, skipped, uncertain, reduced

        original = allocate(candidates) if not refusal else None
        if not refusal and original is None:
            return self._blocked(budget, explain)
        allocation = original
        if prof.compact and (refusal or mandatory.intersection(original[2])):
            order = sorted(candidates, key=lambda key: key not in mandatory)
            for compact in (False, True):
                if refusal and not compact:
                    continue
                attempt = allocate(order, compact=compact)
                if attempt is None:
                    return self._blocked(budget, explain)
                parts, _, _, _, ids = attempt
                if mandatory <= parts.keys() and count(render(parts, ids)) <= budget:
                    allocation = attempt
                    break
        if allocation is None:
            return refusal
        blocks, chosen, skipped, uncertain, reduced = allocation
        if reduced:
            first = next(iter(blocks))
            blocks[first] = render({first: blocks[first]}, reduced)
        # A miss can still need the handbook's general guidance. Never override
        # an explicit exclusion, an active scope or a card that did not fit.
        if (prof.root_on_miss and not self.semantic and not blocks and not skipped
                and query.strip() and not query.lstrip().startswith("/") and not command
                and not any_neg and not private_blocked and self.msg["private_note"] not in uncertain
                and not atlas_rejected
                and not "CONTEXT.md".startswith(exclude)):
            row = self.db.execute("SELECT value FROM meta WHERE key='root_rules'").fetchone()
            if row:
                root = "### CONTEXT.md\n" + row[0]
                if count(root) <= budget:
                    blocks["CONTEXT.md"] = root
                else:
                    skipped.append("CONTEXT.md")
        text = "\n\n".join(blocks.values())
        result = {
            "tokens": count(text),
            "budget": budget,
            "selection": chosen,
            "incertain": uncertain,
            "hors_budget": skipped,
            "contexte": text,
        }
        if reduced:
            result["compact"] = [key for key in blocks if key in reduced]
        if include_sources:
            result["sources"] = [
                {"id": key, "path": self.docs[key]["path"] if key in self.docs else key, "text": value}
                for key, value in blocks.items()
            ]
        if trace:
            result["fallback"] = trace
        if prof.hint_on_miss:
            taken = {s for c in chosen for s in c["sections"]}
            ids, phrasings = [], {}
            for miss in misses:
                if not miss.get("resolved"):
                    if atlas_rejected_paths:
                        allowed_intents = {
                            k: v for k, v in miss["intents"].items()
                            if self.docs[k]["path"] not in atlas_rejected_paths
                        }
                        allowed_cands = [
                            r for r in miss["candidates"]
                            if self.docs[r["id"]]["path"] not in atlas_rejected_paths
                        ]
                        miss_view = {**miss, "candidates": allowed_cands, "intents": allowed_intents}
                    else:
                        allowed_intents = miss["intents"]
                        miss_view = miss
                    phrasings |= allowed_intents
                    ids += self._hints(miss_view, prof.hint_count, taken)
            ids = list(dict.fromkeys(ids))[: prof.hint_count]
            # The menu is listed, never loaded, and only within the budget left.
            room = budget - result["tokens"] - (2 if text else 0)
            menu, menu_text = self._menu(ids, room, count, phrasings) if ids and room > 0 else ([], "")
            result["suggestions"] = menu
            result["suggestions_text"] = menu_text
            result["suggestions_tokens"] = count(menu_text) if menu_text else 0
        return result
