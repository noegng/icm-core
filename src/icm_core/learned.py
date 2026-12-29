# Licensed under the Apache License, Version 2.0.
"""Optional pure-stdlib logistic pair scorer for ICM Core.

Off by default (``[fallback] kind = "none"``). When enabled with
``[fallback] kind = "logistic"`` and ``model = "path/to/model.json"``:

* ``mode = "fallback"`` (default) runs only on clauses the router left
  uncertain (``misses``), over public candidates that already passed the
  privacy, negation, manual, ambiguity and trigger filters. Its ``choose()``
  picks the top candidate when ``prob >= prob_threshold`` and, if
  ``margin_ratio > 0``, ``prob - second_prob >= margin_ratio``.
* ``mode = "select"`` (explicit opt-in) scores the full pool of eligible
  public candidates on every non-pinned, non-private-blocked clause. Its
  ``select()`` keeps the top candidate when ``prob >= prob_threshold`` and,
  if ``margin_ratio > 0``, any additional candidate with
  ``prob >= max(prob_threshold, best_prob - margin_ratio)``.

Threshold precedence: ``LogisticStage`` uses the calibrated ``prob_threshold``
and ``margin_ratio`` stored inside ``model.json`` by default so that the
cross-encoder defaults (``min_score = 0.5``, ``margin = 0.1``) never silently
overwrite them. Only explicit ``min_score`` / ``margin`` keys written in
``icm.toml`` override the model's thresholds.

Privacy invariant: ``PublicCorpusStats`` excludes every section matching
``private_prefixes`` before computing document frequencies, IDF weights,
average lengths, or pool gaps. Adding or modifying private cards therefore
cannot alter any feature vector or probability of a public candidate.
"""

from collections import Counter
import json
import math
import os
import re
import stat
from pathlib import Path

from . import backends, text as text_mod

MAX_BYTES = 1_000_000
MODES = ("fallback", "select")
REQUIRED_KEYS = frozenset({
    "feature_names",
    "weights",
    "bias",
    "mean",
    "std",
    "prob_threshold",
    "margin_ratio",
})

FEATURE_NAMES = (
    "meta_word_jaccard",
    "meta_query_cov",
    "body_word_jaccard",
    "body_query_cov",
    "meta_stem_dice",
    "heading_stem_dice",
    "body_stem_dice",
    "meta_char3_cos",
    "body_char3_cos",
    "meta_char4_cos",
    "body_char4_cos",
    "meta_idf_cov",
    "body_idf_cov",
    "bm25_pool_norm",
    "body_only_stem_cov",
    "heading_exact_hit",
    "pool_bm25_gap",
    "pool_char4_gap",
    "pool_top1_margin",
    "inter_body_idf_char4",
    "clause_len_norm",
    "sec_len_norm",
    "stem_max_idf_ratio",
)


def _norm_text(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text_mod.fold(s)))


def _char_ngrams(s: str, n: int) -> Counter:
    norm = _norm_text(s)
    if len(norm) < n:
        return Counter([norm]) if norm else Counter()
    return Counter(norm[i : i + n] for i in range(len(norm) - n + 1))


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    common = set(a) & set(b)
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def _dice(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return 2.0 * len(a & b) / (len(a) + len(b))


def _finite_float(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Logistic model {name} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"Logistic model {name} must be finite")
    return out


def _is_system_symlink(path: Path) -> bool:
    """Allow macOS root-level system symlinks (/var, /tmp, /etc -> /private/...)."""
    if not path.anchor or path.parent != Path(path.anchor):
        return False
    posix = path.as_posix()
    return posix in {"/var", "/tmp", "/etc"} and os.path.realpath(path) == f"/private{posix}"


def _resolve_no_symlink(path, base=None) -> Path:
    """Resolve model path while rejecting symlinks on the file and traversed parent dirs."""
    raw = Path(path)
    if base is not None and not raw.is_absolute():
        cur = Path(base).resolve()
        for part in raw.parts:
            if part in ("", "."):
                continue
            if part == "..":
                cur = cur.parent
                continue
            cur = cur / part
            if cur.is_symlink():
                raise ValueError(f"Logistic model path must not traverse a symlink: {part}")
        return cur
    if raw.is_symlink():
        raise ValueError(f"Logistic model must not be a symlink: {raw.name}")
    if base is not None:
        base_resolved = Path(base).resolve()
        try:
            rel = raw.relative_to(base_resolved)
        except ValueError:
            rel = None
        if rel is not None:
            cur = base_resolved
            for part in rel.parts:
                if part in ("", "."):
                    continue
                cur = cur / part
                if cur.is_symlink():
                    raise ValueError(f"Logistic model path must not traverse a symlink: {part}")
            return cur
    cur = raw.absolute()
    while True:
        if cur.is_symlink() and not _is_system_symlink(cur):
            raise ValueError(f"Logistic model path must not traverse a symlink: {cur.name}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return raw


def _reject_constant(token: str):
    raise ValueError(f"Logistic model contains non-standard JSON constant: {token}")


def sigmoid(z: float) -> float:
    if z >= 35.0:
        return 1.0
    if z <= -35.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


class PublicCorpusStats:
    """Distributional statistics computed strictly over admissible public sections."""

    def __init__(self, docs: dict, private_prefixes: tuple[str, ...] = ()):
        self.meta_words = {}
        self.body_words = {}
        self.meta_stems = {}
        self.heading_stems = {}
        self.body_stems = {}
        self.body_stem_counts = {}
        self.body_lengths = {}
        self.meta_char3 = {}
        self.body_char3 = {}
        self.meta_char4 = {}
        self.body_char4 = {}
        self.sec_tokens = {}

        df = Counter()
        public_docs = {
            k: d for k, d in docs.items()
            if not (private_prefixes and k.startswith(private_prefixes))
        }
        n_docs = max(1, len(public_docs))
        for k, doc in public_docs.items():
            meta_txt = doc["label"] if "label" in doc else (
                f"{doc.get('title', '')} {doc.get('heading', '')} {doc.get('description', '')}"
            )
            heading_txt = f"{doc.get('title', '')} {doc.get('heading', '')}"
            body_txt = doc.get("body", "")

            mw = text_mod.words(meta_txt)
            bw = text_mod.words(body_txt)
            ms = text_mod.stems(meta_txt)
            hs = text_mod.stems(heading_txt)
            bs = text_mod.stems(body_txt)
            norm_tokens = [
                text_mod.stem(w)
                for w in re.findall(r"[a-z0-9]+", text_mod.fold(body_txt))
                if (len(w) > 2 or w in ("qa", "ui", "ux")) and w not in text_mod.STOP
            ]

            self.meta_words[k] = mw
            self.body_words[k] = bw
            self.meta_stems[k] = ms
            self.heading_stems[k] = hs
            self.body_stems[k] = bs
            self.body_stem_counts[k] = Counter(norm_tokens)
            self.body_lengths[k] = max(1, len(norm_tokens))
            self.meta_char3[k] = _char_ngrams(meta_txt, 3)
            self.body_char3[k] = _char_ngrams(body_txt, 3)
            self.meta_char4[k] = _char_ngrams(meta_txt, 4)
            self.body_char4[k] = _char_ngrams(body_txt, 4)
            self.sec_tokens[k] = backends.estimate(body_txt)

            for st in (ms | bs):
                df[st] += 1

        self.avg_body_len = sum(self.body_lengths.values()) / n_docs
        self.idf = {st: math.log(1.0 + (n_docs - c + 0.5) / (c + 0.5)) for st, c in df.items()}
        self.default_idf = math.log(1.0 + (n_docs + 0.5) / 0.5)
        self.max_idf = max(self.idf.values(), default=self.default_idf)

    def _bm25(self, k: str, q_stems: set[str], k1: float = 1.2, b: float = 0.75) -> float:
        tf_map = self.body_stem_counts[k]
        dl = self.body_lengths[k]
        denom_base = k1 * (1.0 - b + b * dl / self.avg_body_len)
        score = 0.0
        for st in q_stems:
            tf = tf_map.get(st, 0)
            if tf:
                idf = self.idf.get(st, self.default_idf)
                score += idf * (tf * (k1 + 1.0)) / (tf + denom_base)
        return score

    def extract_pool(self, clause: str, candidate_ids: list[str]) -> dict[str, list[float]]:
        """Extract generic feature vectors for every eligible public candidate in pool."""
        if not candidate_ids:
            return {}
        q_words = text_mod.words(clause)
        q_info = q_words - text_mod.WEAK
        q_stems = text_mod.stems(clause)
        q_char3 = _char_ngrams(clause, 3)
        q_char4 = _char_ngrams(clause, 4)

        q_idf_sum = sum(self.idf.get(st, self.default_idf) for st in q_stems) or 1e-9
        clause_len_norm = min(1.0, len(q_stems) / 10.0)

        raw = {}
        bm_vals = {}
        char4_vals = {}
        combo_vals = []

        for k in candidate_ids:
            if k not in self.body_stems:
                continue
            mw, bw = self.meta_words[k], self.body_words[k]
            ms, hs, bs = self.meta_stems[k], self.heading_stems[k], self.body_stems[k]

            meta_word_jaccard = _jaccard(q_words, mw)
            meta_query_cov = len(q_info & mw) / max(1, len(q_info)) if q_info else 0.0
            body_word_jaccard = _jaccard(q_words, bw)
            body_query_cov = len(q_info & bw) / max(1, len(q_info)) if q_info else 0.0
            meta_stem_dice = _dice(q_stems, ms)
            heading_stem_dice = _dice(q_stems, hs)
            body_stem_dice = _dice(q_stems, bs)
            meta_char3_cos = _cosine(q_char3, self.meta_char3[k])
            body_char3_cos = _cosine(q_char3, self.body_char3[k])
            meta_char4_cos = _cosine(q_char4, self.meta_char4[k])
            body_char4_cos = _cosine(q_char4, self.body_char4[k])

            meta_hits = q_stems & ms
            body_hits = q_stems & bs
            all_hits = meta_hits | body_hits
            body_only = body_hits - ms

            meta_idf_cov = (
                sum(self.idf.get(st, self.default_idf) for st in meta_hits) / q_idf_sum if q_stems else 0.0
            )
            body_idf_cov = (
                sum(self.idf.get(st, self.default_idf) for st in body_hits) / q_idf_sum if q_stems else 0.0
            )
            body_only_stem_cov = len(body_only) / max(1, len(q_stems)) if q_stems else 0.0
            heading_exact_hit = 1.0 if (q_stems & hs) else 0.0
            stem_max_idf_ratio = (
                (sum(self.idf.get(st, 0.0) for st in all_hits) / len(all_hits)) / max(1e-9, self.max_idf)
                if all_hits else 0.0
            )
            bm = self._bm25(k, q_stems)
            bm_vals[k] = bm
            char4_vals[k] = body_char4_cos
            combo_vals.append(body_idf_cov + body_char4_cos)
            raw[k] = {
                "meta_word_jaccard": meta_word_jaccard,
                "meta_query_cov": meta_query_cov,
                "body_word_jaccard": body_word_jaccard,
                "body_query_cov": body_query_cov,
                "meta_stem_dice": meta_stem_dice,
                "heading_stem_dice": heading_stem_dice,
                "body_stem_dice": body_stem_dice,
                "meta_char3_cos": meta_char3_cos,
                "body_char3_cos": body_char3_cos,
                "meta_char4_cos": meta_char4_cos,
                "body_char4_cos": body_char4_cos,
                "meta_idf_cov": meta_idf_cov,
                "body_idf_cov": body_idf_cov,
                "body_only_stem_cov": body_only_stem_cov,
                "heading_exact_hit": heading_exact_hit,
                "inter_body_idf_char4": body_idf_cov * body_char4_cos,
                "clause_len_norm": clause_len_norm,
                "sec_len_norm": min(1.0, math.log1p(self.sec_tokens[k]) / 6.0),
                "stem_max_idf_ratio": stem_max_idf_ratio,
            }

        max_bm = max(bm_vals.values(), default=0.0)
        sorted_combo = sorted(combo_vals, reverse=True)
        top1_margin = (
            (sorted_combo[0] - sorted_combo[1])
            if len(sorted_combo) >= 2
            else (sorted_combo[0] if sorted_combo else 0.0)
        )

        out = {}
        for k, d in raw.items():
            bm_norm = (bm_vals[k] / max_bm) if max_bm > 1e-9 else 0.0
            other_bm = (
                max((v / max_bm for ok, v in bm_vals.items() if ok != k), default=0.0)
                if max_bm > 1e-9 else 0.0
            )
            other_c4 = max((v for ok, v in char4_vals.items() if ok != k), default=0.0)
            d["bm25_pool_norm"] = bm_norm
            d["pool_bm25_gap"] = bm_norm - other_bm
            d["pool_char4_gap"] = char4_vals[k] - other_c4
            d["pool_top1_margin"] = top1_margin
            out[k] = [float(d[name]) for name in FEATURE_NAMES]
        return out


class LogisticPairModel:
    """Validated standardized binary logistic regression over generic pair features."""

    def __init__(
        self,
        *,
        feature_names,
        weights,
        bias,
        mean,
        std,
        prob_threshold,
        margin_ratio,
    ):
        if not isinstance(feature_names, (list, tuple)) or list(feature_names) != list(FEATURE_NAMES):
            raise ValueError("Logistic model feature_names do not match expected schema")
        n = len(FEATURE_NAMES)
        for name, seq in (("weights", weights), ("mean", mean), ("std", std)):
            if not isinstance(seq, (list, tuple)) or len(seq) != n:
                raise ValueError(f"Logistic model {name} must have length {n}")
        self.feature_names = list(FEATURE_NAMES)
        self.weights = [_finite_float(v, f"weights[{i}]") for i, v in enumerate(weights)]
        self.mean = [_finite_float(v, f"mean[{i}]") for i, v in enumerate(mean)]
        self.std = [_finite_float(v, f"std[{i}]") for i, v in enumerate(std)]
        if any(s <= 0.0 for s in self.std):
            raise ValueError("Logistic model std entries must be strictly positive")
        self.bias = _finite_float(bias, "bias")
        self.prob_threshold = _finite_float(prob_threshold, "prob_threshold")
        self.margin_ratio = _finite_float(margin_ratio, "margin_ratio")
        if not 0.0 <= self.prob_threshold <= 1.0:
            raise ValueError("Logistic model prob_threshold must be between 0 and 1")
        if self.margin_ratio < 0.0:
            raise ValueError("Logistic model margin_ratio must be non-negative")

    def _standardize(self, x: list[float]) -> list[float]:
        return [(xi - mi) / si for xi, mi, si in zip(x, self.mean, self.std)]

    def predict_proba_row(self, x: list[float]) -> float:
        if len(x) != len(self.feature_names):
            raise ValueError("Feature dimension mismatch")
        xs = self._standardize(x)
        z = self.bias + sum(w * xi for w, xi in zip(self.weights, xs))
        return sigmoid(z)

    def predict_proba(self, rows: list[list[float]]) -> list[float]:
        return [self.predict_proba_row(x) for x in rows]

    @classmethod
    def load(cls, path, *, base=None) -> "LogisticPairModel":
        target = _resolve_no_symlink(path, base=base)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(target, flags)
        except OSError:
            raise ValueError(f"Logistic model file missing or unreadable: {target.name}") from None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"Logistic model must be a regular file: {target.name}")
            with os.fdopen(fd, "rb") as src:
                fd = -1
                raw = src.read(MAX_BYTES + 1)
        except OSError:
            raise ValueError(f"Logistic model file unreadable: {target.name}") from None
        finally:
            if fd >= 0:
                os.close(fd)
        if len(raw) > MAX_BYTES:
            raise ValueError(f"Logistic model file too large (max {MAX_BYTES} bytes)")
        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError(f"Invalid logistic model JSON: {exc}") from None
        except ValueError as exc:
            raise ValueError(str(exc)) from None
        if not isinstance(data, dict):
            raise ValueError("Logistic model JSON must be an object")
        missing = sorted(REQUIRED_KEYS - set(data))
        extra = sorted(set(data) - REQUIRED_KEYS)
        if missing or extra:
            raise ValueError(f"Logistic model schema mismatch (missing={missing}, extra={extra})")
        return cls(**data)


class LogisticStage:
    """Optional logistic scorer for ``fallback`` (uncertain only) or ``select`` (opt-in)."""

    name = "logistic"

    def __init__(self, model_path, *, mode="fallback", prob_threshold=None, margin_ratio=None, base=None):
        if mode not in MODES:
            raise ValueError(f"Logistic stage mode must be one of {list(MODES)}")
        self.model = LogisticPairModel.load(model_path, base=base)
        self.mode = mode
        self.prob_threshold = (
            self.model.prob_threshold if prob_threshold is None else _finite_float(prob_threshold, "prob_threshold")
        )
        self.margin_ratio = (
            self.model.margin_ratio if margin_ratio is None else _finite_float(margin_ratio, "margin_ratio")
        )
        if not 0.0 <= self.prob_threshold <= 1.0:
            raise ValueError("Logistic stage prob_threshold must be between 0 and 1")
        if self.margin_ratio < 0.0:
            raise ValueError("Logistic stage margin_ratio must be non-negative")

    def _score_pool(self, query, candidates, corpus_stats=None):
        if not candidates:
            return []
        stats = corpus_stats
        if stats is None:
            stats = PublicCorpusStats({c["id"]: c for c in candidates}, private_prefixes=())
        cand_ids = [c["id"] for c in candidates]
        feats = stats.extract_pool(query, cand_ids)
        scored = []
        for c in candidates:
            k = c["id"]
            if k not in feats:
                continue
            p = self.model.predict_proba_row(feats[k])
            if not math.isfinite(p):
                raise ValueError("non-finite logistic probability")
            scored.append((p, k))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return scored

    def choose(self, query, candidates, *, corpus_stats=None):
        """Second-stage single-choice contract (``mode = "fallback"``)."""
        try:
            scored = self._score_pool(query, candidates, corpus_stats=corpus_stats)
        except Exception:
            return None, "error"
        if not scored:
            return None, "none"
        best_p, best_id = scored[0]
        second_p = scored[1][0] if len(scored) > 1 else 0.0
        if best_p >= self.prob_threshold and (self.margin_ratio <= 0.0 or best_p - second_p >= self.margin_ratio):
            return best_id, "chosen"
        return None, "none"

    def select(self, query, candidates, *, corpus_stats=None, details=None):
        """Full-pool selection contract (``mode = "select"``)."""
        try:
            scored = self._score_pool(query, candidates, corpus_stats=corpus_stats)
        except Exception:
            return [], "error"
        if details is not None:
            for p, k in scored:
                details[k] = round(p, 4)
        if not scored:
            return [], "none"
        best_p, best_id = scored[0]
        if best_p < self.prob_threshold:
            return [], "none"
        selected = [{"id": best_id, "score": round(best_p, 4)}]
        if self.margin_ratio > 0.0 and len(scored) > 1:
            cutoff = max(self.prob_threshold, best_p - self.margin_ratio)
            for p, k in scored[1:]:
                if p >= cutoff:
                    selected.append({"id": k, "score": round(p, 4)})
        return selected, "chosen"
