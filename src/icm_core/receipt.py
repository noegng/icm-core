"""Routing receipts: enough to replay a decision, nothing that repeats the request.

``icm-core route REQUEST --receipt FILE`` writes one JSON file, and only when asked.
It names the versions that produced the decision (engine, index, profile), the
options and the outcome. The request itself is left out unless ``--with-request``
is given; private sections are counted, never named, and the context digest is then
omitted. ``icm-core replay FILE REQUEST`` routes again and compares.

A receipt shows what was selected. It does not prove that an agent read or applied it.
"""

import hashlib
import json
from pathlib import Path

from . import __version__
from .lifecycle import iso_date

VERSION = 1
OPTIONS = {"budget": int, "as_of": str, "point_in_time": bool, "history": bool, "scopes": list, "include_private": bool}
INPUTS = ("engine", "index", "profile", "backend", "token_counter")
MAX_BYTES = 1_000_000


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def engine_digest():
    """Version alone is not enough: a source checkout changes without a new version."""
    here = Path(__file__).resolve().parent
    parts = [p.name.encode() + b"\0" + p.read_bytes() for p in sorted(here.glob("*.py"))]
    return f"{__version__}+{_sha(b''.join(parts))[:16]}"


def index_digest(db):
    rows = db.execute("SELECT id,digest FROM docs ORDER BY id").fetchall()
    meta = db.execute("SELECT key,value FROM meta WHERE key IN ('schema','root_rules','anchors') ORDER BY key").fetchall()
    return _sha(json.dumps([rows, meta], ensure_ascii=False).encode())


def make(result, options, *, engine, index, profile, private, request=None):
    """Build a receipt from a ``Session.route`` result."""
    def hidden(key):
        return bool(private) and key.startswith(tuple(private))

    sections = [s for item in result["selection"] for s in item["sections"]]
    secret = sum(map(hidden, sections))
    touched = secret or any(map(hidden, result["hors_budget"])) or (options["include_private"] and private)
    data = {
        "receipt": VERSION,
        "engine": engine, "index": index, "profile": profile,
        "backend": result["backend"], "token_counter": result["token_counter"],
        "options": options,
        "decision": {
            "sections": [s for s in sections if not hidden(s)],
            "private_sections": secret,
            "over_budget": [s for s in result["hors_budget"] if not hidden(s)],
            "uncertain_clauses": len(result["incertain"]),
            "withheld": [{"id": w["id"], "reason": w["reason"]} for w in result.get("withheld", [])
                         if not hidden(w["id"])],
            "tokens": result["tokens"],
            "context_sha256": None if touched else _sha(result["contexte"].encode()),
        },
    }
    if result.get("blocked"):
        data["decision"]["blocked"] = True
    if request is not None:
        data["request"] = request
    return data


def write(path, data):
    """Create the file; an existing one is never overwritten."""
    with open(path, "x", encoding="utf-8") as out:
        out.write(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def read(path):
    """Load and validate a receipt. It is data from a file: nothing in it is trusted."""
    with open(path, "rb") as src:
        raw = src.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{path}: receipt too large")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError(f"{path}: not a receipt (invalid JSON)") from None
    options = data.get("options") if isinstance(data, dict) else None
    good = (isinstance(options, dict) and type(data.get("receipt")) is int and data["receipt"] == VERSION
            and isinstance(data.get("decision"), dict)
            and set(options) == set(OPTIONS) and all(type(options[k]) is t for k, t in OPTIONS.items())
            and options["budget"] >= 1 and iso_date(options["as_of"]) and all(isinstance(s, str) for s in options["scopes"])
            and isinstance(data.get("request", ""), str))
    if not good:
        raise ValueError(f"{path}: not a receipt of version {VERSION}")
    return data


def compare(old, new):
    """What differs between two receipts: the inputs that moved, then the decision."""
    decision = sorted(k for k in set(old["decision"]) | set(new["decision"])
                      if old["decision"].get(k) != new["decision"].get(k))
    return {"same_decision": not decision, "changed_inputs": [k for k in INPUTS if old.get(k) != new.get(k)],
            "changed_decision": decision}
