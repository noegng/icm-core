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
"""

import json
import re

from .library import command_index, fold, phrase
from .profile import Profile
from .text import SPLIT, WEAK, stems, words

# Base similarity used when no encoder is configured. With it, a section needs
# at least one strong label hit or a BM25 match to clear the 0.81 floor.
LEXICAL_BASE = 0.8
FLOOR = 0.81
WINDOW = 0.028
SOLO_COSINE = 0.885
SOLO_MARGIN = 0.015
LESSON = 0.935

# Intent matching (implicit requests). Fixed on the development split of
# benchmark/implicit before its freeze; never tuned on its test split.
INTENT_COSINE = 0.9       # E5 query-to-query floor
ANCHOR_MARGIN = 0.02      # over the closest negative anchor
INTENT_MARGIN = 0.01      # over the best intent of another card
INTENT_MIN_STEMS = 2      # lexical: shared informative stems
INTENT_DICE = 0.6         # lexical: Dice overlap of clause and intent stems
INTENT_LEAD = 0.2         # lexical: Dice lead over another card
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


class Router:
    def __init__(self, db, encode=None, profile=None, fallback=None):
        self.db, self.encode, self.fallback = db, encode, fallback
        self.profile = profile or Profile()
        self.msg = self.profile.messages
        rows = db.execute("SELECT id,data,vector FROM docs ORDER BY id").fetchall()
        self.docs = {k: json.loads(data) for k, data, _ in rows}
        self.semantic = encode is not None
        if self.semantic and rows:
            import numpy as np

            self._np = np
            self.vecs = np.stack([np.frombuffer(v, dtype=np.float32) for _, _, v in rows])
        self.labels = {k: words(r["label"]) for k, r in self.docs.items()}
        self.weak = {k: words(" ".join(r.get("weak", []))) for k, r in self.docs.items()}
        self.triggers = {k: [phrase(t) for t in r.get("triggers", [])] for k, r in self.docs.items()}
        self.commands, self.manual = command_index(self.docs)
        self.required, self.scopes, self.mode_rules = {}, {}, {}
        for key, doc in self.docs.items():
            if doc.get("required_for") and key not in self.manual:
                terms = doc["required_for"]
                self.required[key] = [phrase(t) for t in terms if not t.startswith("/")]
                for mode in terms:
                    if mode.startswith("/"):
                        self.mode_rules.setdefault(mode, []).append(key)
            for path, terms in doc.get("scopes", {}).items():
                if path not in self.scopes:
                    self.scopes[path] = (dict(doc["parents"])[path], [phrase(t) for t in terms])
        self.examples = {}
        if self.semantic and db.execute("SELECT 1 FROM sqlite_master WHERE name='examples'").fetchone():
            np = self._np
            self.examples = {
                key: np.frombuffer(v, dtype=np.float32)
                for key, v in db.execute("SELECT id,vector FROM examples")
            }
        # A lesson inherits its card's title and tags: those shared words alone
        # must not load every sibling lesson.
        self.lesson_terms = {
            k: words(self.docs[k]["body"].partition("\n")[2]) for k in self.examples if k in self.docs
        }
        self.by_path = {}
        for k, r in self.docs.items():
            self.by_path.setdefault(r["path"], []).append(k)
        meta = dict(db.execute("SELECT key,value FROM meta")) if self._has("meta") else {}
        self.auto_weak = auto_weak_words(meta.get("label_df"), self.profile.auto_weak)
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

    def _has(self, table):
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None

    # -- scoring -----------------------------------------------------------
    def _bm25(self, q):
        bm_q = q - WEAK
        if not bm_q:
            return {}
        expr = " OR ".join('"' + w + '"' for w in sorted(bm_q))
        matches = self.db.execute("SELECT id,bm25(terms,0,4,1) FROM terms WHERE terms MATCH ?", (expr,))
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

    def _filter_part(self, ranked, terms, normalized_part, excluded_prefixes):
        filtered = []
        for r in ranked:
            key = r["id"]
            if key in self.manual or (excluded_prefixes and key.startswith(excluded_prefixes)):
                continue
            # Resolve homonyms only inside the clause that contains them.
            if any(key.startswith(prefix) and pattern.search(normalized_part)
                   for prefix, pattern in self.profile.ambiguous):
                continue
            if self.triggers[key]:
                matched = [t for t in self.triggers[key] if t in normalized_part]
                if not matched:
                    continue
                if not any(words(t) - WEAK for t in matched) and not r["indices"]:
                    continue
            if key in self.lesson_terms:
                specific = (terms & (self.lesson_terms[key] - self.labels[key])) - WEAK
                if not specific and r["example"] < LESSON:
                    continue
                r["indices"] = sorted(set(r["indices"]) | specific)
            if (len(r["indices"]) == 1 and r["indices"][0] in self.weak[key]
                    and r["example"] < LESSON and r["cosine"] < SOLO_COSINE):
                continue
            filtered.append(r)
        return filtered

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

    def _intent_match(self, part, vector, normalized_part, part_excluded, exclude):
        keys = [k for k in self.intents if self._eligible(k, normalized_part, part_excluded, exclude)]
        if not keys:
            return None
        q = stems(part)
        best = {}
        for k in keys:
            for text, istems, ivec in self.intents[k]:
                if self.semantic:
                    value = float(ivec @ vector)
                else:
                    hits = q & istems
                    if len(hits) < INTENT_MIN_STEMS:
                        continue
                    value = 2 * len(hits) / (len(q) + len(istems))
                if value > best.get(k, (-1.0,))[0]:
                    best[k] = (value, text)
        if not best:
            return None
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
        key, (value, text) = ranked[0]
        path = self.docs[key]["path"]
        second = max((v for k, (v, _) in ranked[1:] if self.docs[k]["path"] != path), default=None)
        if self.semantic:
            anchor = float((self.anchor_vecs @ vector).max()) if self.anchor_vecs is not None else -1.0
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
        return {
            "id": key, "score": round(value, 4), "cosine": round(value, 4) if self.semantic else 0.0,
            "indices": sorted(words(text) & words(part)), "example": 0.0, "via": "intent", "intent": text,
            "bundle": self.docs[key].get("intent_scope") == "card",
        }

    def _evidence(self, ranked):
        """Ranked public candidates with some evidence (lexical mode: above the flat base)."""
        if self.semantic:
            return [r for r in ranked if r["score"] >= FLOOR]
        return [r for r in ranked if r["score"] > LEXICAL_BASE]

    def _menu(self, ids, room, count):
        lines, kept = [self.msg["hint_header"]], []
        for k in ids:
            doc = self.docs[k]
            line = f"- {k} — {doc.get('description') or doc['title']}"
            if count("\n".join(lines + [line])) > room:
                break
            lines.append(line)
            kept.append({"id": k, "description": doc.get("description") or doc["title"]})
        return kept, ("\n".join(lines) if kept else "")

    # -- routing -----------------------------------------------------------
    def _visible_commands(self, exclude):
        """Command aliases whose card is not under an excluded (private) prefix."""
        return {alias: key for alias, key in self.commands.items()
                if not (exclude and self.docs[key]["path"].startswith(exclude))}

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
        lines.extend(f"{name} — {desc}" for name, desc in descriptions.items())
        text = "\n".join(lines)
        tokens = count(text)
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

    def route(self, query, budget, count, *, exclude=()):
        """Return the context for ``query``. ``exclude`` lists private prefixes."""
        prof = self.profile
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
        domains = prof.negation_domains
        negatable = prof.negated_prefixes
        cleaned_parts, any_neg = [], set()
        for raw_part in filter(str.strip, SPLIT.split(query)):
            cleaned, negated = strip_negations(raw_part.strip(), domains)
            any_neg |= negated
            if cleaned.strip():
                cleaned_parts.append((cleaned.strip(), negated))
        # Domain obligations come before ranking and the card budget. A local
        # negation must not disable a domain that is really active, nor a command.
        positive_full = phrase(" ".join(p for p, _ in cleaned_parts))
        active = {prefix: self._scope_active(prefix, positive_full, exclude) for prefix in negatable}
        global_excluded = {
            prefix for prefix in negatable
            if prefix in any_neg and not active[prefix] and not (command and command.startswith(prefix))
        }
        blocks = {
            path: f"### {path}\n{rules}"
            for path, (rules, phrases) in self.scopes.items()
            if not path.startswith(exclude)
            and any(t in positive_full for t in phrases)
            and not any(path.startswith(p) for p in global_excluded)
        }
        if blocks and count("\n\n".join(blocks.values())) > budget:
            return {
                "tokens": 0, "budget": budget, "selection": [], "contexte": "",
                "incertain": [self.msg["scope_over_budget"]], "hors_budget": list(blocks),
            }
        groups, uncertain, misses = [], [], []
        private_blocked = False
        excluded_candidates, positive_candidates = set(), set()
        if query.strip() and not command and not cleaned_parts:
            uncertain.append(query.strip())
        for part, part_neg in cleaned_parts:
            part_excluded = tuple(sorted(set(part_neg) | global_excluded))
            normalized_part = phrase(part)
            all_pinned = [
                key for key, phrases in self.required.items()
                if any(t in normalized_part for t in phrases)
                and not (part_excluded and key.startswith(part_excluded))
            ]
            pinned = [{"id": key, "required": True} for key in all_pinned if not key.startswith(exclude)]
            if len(pinned) < len(all_pinned):
                private_blocked = True
            for rule in prof.scoped_pins:
                pin, scope = rule["pin"], rule["scope"]
                if (part_excluded and scope.startswith(part_excluded)) or pin.startswith(exclude):
                    continue
                if pin not in self.docs or not self._scope_active(scope, positive_full, exclude):
                    continue
                strong = rule["pattern"].search(normalized_part)
                weak = rule["weak_pattern"] and rule["weak_pattern"].search(normalized_part)
                if not (strong or weak):
                    continue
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
                groups.append(pinned + self._pinned_lessons((part, query), pinned))
                continue
            terms = words(part)
            if not self.docs or not terms:
                uncertain.append(part)
                continue
            bm = self._bm25(terms)
            vector, scores = self._similarities(part)
            # Leave private cards out BEFORE computing the best public score.
            public_ranked = self._score_docs(terms, normalized_part, vector, scores, bm, exclude=exclude)
            ranked = self._filter_part(public_ranked, terms, normalized_part, part_excluded)
            selected = []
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
            if not selected and self.intents:
                hit = self._intent_match(part, vector, normalized_part, part_excluded, exclude)
                if hit:
                    selected = [hit]
            part_blocked = False
            if exclude:
                priv_ranked = self._score_docs(terms, normalized_part, vector, scores, bm, only_prefix=exclude)
                priv = self._filter_part(priv_ranked, terms, normalized_part, part_excluded)
                priv_sel = [r for r in priv if (r["indices"] or r["example"] >= LESSON) and r["score"] >= FLOOR]
                if priv_sel and (not selected or selected[0].get("via") == "intent"
                                 or priv_sel[0]["score"] > selected[0]["score"]):
                    private_blocked = part_blocked = True
            if not selected or (not selected[0]["indices"] and selected[0].get("via") != "intent"):
                uncertain.append(part)
                if not part_blocked and not selected:
                    misses.append({"part": part, "selected": selected, "excluded": bool(part_excluded),
                                   "candidates": [r for r in self._evidence(ranked)
                                                  if self._eligible(r["id"], normalized_part, part_excluded, exclude)]})
            elif part_excluded:
                excluded_candidates.update(r["id"] for r in selected)
            else:
                positive_candidates.update(r["id"] for r in selected)
            groups.append(selected)
            if misses and misses[-1]["selected"] is selected:
                misses[-1]["group"] = len(groups) - 1
        trace = []
        if self.fallback is not None:
            for miss in misses:
                pool = miss["candidates"][: self.profile.fallback["top_k"]]
                if not pool:
                    continue
                choice, status = self.fallback.choose(
                    miss["part"], [{**self.docs[r["id"]], "id": r["id"]} for r in pool])
                trace.append({"clause": miss["part"], "status": status, "choice": choice})
                if choice is None:
                    continue
                entry = next(r for r in pool if r["id"] == choice)
                groups[miss["group"]] = [{**entry, "via": "fallback"}]
                uncertain.remove(miss["part"])
                miss["resolved"] = True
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
        # A domain card completes a mode only when its scope is active.
        supplements = {}
        for mode, keys in self.mode_rules.items():
            mode_key = self.commands.get(mode)
            if mode_key not in candidates:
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
                    supplements[key] = {"id": key, "required": True}
        # A supplement completes the task without pushing its ranking out.
        for sid, commands in prof.supplements:
            if sid in self.docs and not sid.startswith(exclude) and (
                head in commands or any(t.strip() and t in positive_full for t in self.triggers[sid])
            ):
                candidates.pop(sid, None)
                supplements[sid] = {"id": sid, "required": True}
        if supplements:
            candidates = ({command: candidates[command]} if command else {}) | supplements | candidates
        chosen, skipped = [], []
        for k, r in candidates.items():
            if k.startswith(exclude):
                if self.msg["private_note"] not in uncertain:
                    uncertain.append(self.msg["private_note"])
                continue
            doc = self.docs[k]
            if k in blocks:
                continue
            trial = blocks.copy()
            for path, rules in doc["parents"]:
                trial[path] = f"### {path}\n{rules}"
            # For targeted cards, never separate a finding from its limits and sources.
            bundle = [k]
            if self.triggers[k] or "command" in r or r.get("required") or r.get("bundle"):
                bundle = [ref for ref in self.by_path[doc["path"]] if ref == k or ref not in self.examples]
            heading = f"### {doc['path']} · {doc['title']}\n"
            for ref in sorted(bundle, key=lambda x: int(x.rsplit("#", 1)[1])):
                if ref not in trial:
                    trial[ref] = heading + self.docs[ref]["body"]
                heading = ""
            if count("\n\n".join(trial.values())) > budget:
                skipped.append(k)
                if r.get("required") or "command" in r:
                    uncertain.append(self.msg["required_over_budget"])
                    break
                continue
            blocks = trial
            chosen.append({**{k: v for k, v in r.items() if k != "bundle"}, "sections": bundle})
        # A miss can still need the handbook's general guidance. Never override
        # an explicit exclusion, an active scope or a card that did not fit.
        if (prof.root_on_miss and not self.semantic and not blocks and not skipped
                and query.strip() and not query.lstrip().startswith("/") and not command
                and not any_neg and not private_blocked and self.msg["private_note"] not in uncertain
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
        if trace:
            result["fallback"] = trace
        if prof.hint_on_miss:
            taken = {s for c in chosen for s in c["sections"]}
            ids = []
            for miss in misses:
                if not miss.get("resolved"):
                    ids += [r["id"] for r in miss["candidates"][: prof.hint_count] if r["id"] not in taken]
            ids = list(dict.fromkeys(ids))[: prof.hint_count]
            # The menu is listed, never loaded, and only within the budget left.
            room = budget - result["tokens"] - (2 if text else 0)
            menu, menu_text = self._menu(ids, room, count) if ids and room > 0 else ([], "")
            result["suggestions"] = menu
            result["suggestions_text"] = menu_text
            result["suggestions_tokens"] = count(menu_text) if menu_text else 0
        return result
