"""Optional second stage, consulted only for clauses the router left uncertain.

Off by default (``[fallback] kind = "none"``). The router hands over a short list
of public candidates that already passed the private, negation, ambiguity and
trigger filters; a stage may pick one of them or none. It never sees private or
negated cards, never adds a card of its own and never touches the budget: the
engine rebuilds the parents, enforces the budget and marks the choice
``"via": "fallback"``. Any error, timeout or answer outside the list means "no
choice" (silent fallback to the uncertain result).

Three stages are provided:

* ``command``: an external classifier (for instance a small LLM wrapper chosen
  by the user). stdin: ``{"query", "candidates": [{id, title, heading,
  description}], "allowed": [ids..., "NONE"]}``; stdout: ``{"choice": "<id>"}``
  or ``{"choice": "NONE"}``.
* ``cross-encoder``: a local ONNX reranker (``model.onnx`` + ``tokenizer.json``
  in ``model_dir``), same ``onnxruntime`` stack as the E5 backend, deterministic.
  It picks the best candidate only above ``min_score`` and ahead of the second by
  ``margin``.
* ``logistic``: an optional pure-stdlib L2 logistic pair scorer (``learned.py``)
  loaded from a validated JSON file (``model``). Uses ``model.json``'s
  ``prob_threshold`` and ``margin_ratio`` unless ``min_score`` / ``margin`` are
  explicitly set in ``icm.toml``. Supports ``mode = "fallback"`` (default,
  uncertain clauses only) and ``mode = "select"`` (explicit opt-in, full pool
  of eligible public candidates).
"""

import json
import math
import subprocess
from pathlib import Path

NONE = "NONE"


def _public(candidate):
    return {k: candidate.get(k, "") for k in ("id", "title", "heading", "description")}


class CommandStage:
    name = "command"

    def __init__(self, argv, timeout):
        self.argv, self.timeout = list(argv), float(timeout)

    def choose(self, query, candidates):
        ids = [c["id"] for c in candidates]
        payload = {"query": query, "candidates": [_public(c) for c in candidates], "allowed": ids + [NONE]}
        try:
            proc = subprocess.run(self.argv, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=self.timeout, check=False)
            if proc.returncode != 0:
                return None, "error"
            choice = json.loads(proc.stdout).get("choice")
        except (OSError, UnicodeError, subprocess.TimeoutExpired, json.JSONDecodeError, AttributeError):
            return None, "error"
        if choice == NONE:
            return None, "none"
        if choice in ids:
            return choice, "chosen"
        return None, "error"  # outside the allowed list: ignored


class CrossEncoderStage:
    name = "cross-encoder"

    def __init__(self, folder, min_score, margin):
        try:
            import numpy as np
            import onnxruntime as rt
            from tokenizers import Tokenizer
        except ImportError:
            raise ValueError("The cross-encoder stage needs the e5 extra (numpy, onnxruntime, tokenizers)") from None

        folder = Path(folder)
        for name in ("model.onnx", "tokenizer.json"):
            if not (folder / name).is_file() or (folder / name).is_symlink():
                raise ValueError(f"Cross-encoder file missing: {name}")
        self._np = np
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        cfg = rt.SessionOptions()
        cfg.intra_op_num_threads = 1  # deterministic summation order
        self.session = rt.InferenceSession(str(folder / "model.onnx"), cfg, providers=["CPUExecutionProvider"])
        self.min_score, self.margin = min_score, margin

    def score(self, query, passage):
        np = self._np
        x = self.tok.encode(query, passage)
        inputs = {"input_ids": x.ids, "attention_mask": x.attention_mask, "token_type_ids": x.type_ids}
        logits = self.session.run(
            None, {k.name: np.array([inputs[k.name]], dtype=np.int64) for k in self.session.get_inputs()})[0]
        value = float(np.asarray(logits).reshape(-1)[-1])
        if not math.isfinite(value):
            raise ValueError("non-finite reranker score")  # choose() falls back to "no choice"
        value = max(-60.0, min(60.0, value))
        return 1 / (1 + math.exp(-value))

    def choose(self, query, candidates):
        try:
            scored = sorted(((self.score(query, f"{c['title']} {c['heading']}. {c['description']} {c['body']}"),
                              c["id"]) for c in candidates), reverse=True)
        except Exception:  # a broken model must never break routing
            return None, "error"
        if not scored:
            return None, "none"
        best, second = scored[0][0], scored[1][0] if len(scored) > 1 else 0.0
        if best >= self.min_score and best - second >= self.margin:
            return scored[0][1], "chosen"
        return None, "none"


def build(config, library, *, explicit=()):
    """Return a stage or None. Configuration errors surface; runtime errors never do."""
    kind = config.get("kind", "none")
    if kind == "none":
        return None
    if kind == "command":
        return CommandStage(config["command"], config["timeout"])
    if kind == "logistic":
        from .learned import LogisticStage

        raw_model = Path(config["model"]).expanduser()
        prob_threshold = config["min_score"] if "min_score" in explicit else None
        margin_ratio = config["margin"] if "margin" in explicit else None
        return LogisticStage(
            raw_model,
            mode=config.get("mode", "fallback"),
            prob_threshold=prob_threshold,
            margin_ratio=margin_ratio,
            base=library,
        )
    folder = Path(config["model_dir"]).expanduser()
    if not folder.is_absolute():
        folder = Path(library) / folder
    return CrossEncoderStage(folder, config["min_score"], config["margin"])
