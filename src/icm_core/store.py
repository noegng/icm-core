"""SQLite index: sections, optional vectors, lessons, intents, anchors and an FTS5 table."""

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from .library import parse, scan
from .text import words

SCHEMA_VERSION = "icm-core-1"


def schema(backend):
    return f"{SCHEMA_VERSION}:{backend}"


def connect(path, *, read_only=False, existing=False):
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Index and state directory must not be symlinks. Choose a separate --state directory.")
    if read_only:
        if not path.is_file():
            raise FileNotFoundError(f"Index missing: {path}. Run `icm-core index` first.")
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)  # escapes ? # %
        db.execute("PRAGMA query_only=ON")
        return db
    if existing:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=1)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return sqlite3.connect(path)


def digest(data, backend):
    return hashlib.sha256((schema(backend) + data).encode()).hexdigest()


def digests(records, backend):
    return {k: digest(json.dumps(r, ensure_ascii=False), backend) for k, r in records.items()}


def root_rules(root, records):
    if records:
        return next(iter(records.values()))["parents"][0][1]
    return parse(Path(root) / "CONTEXT.md", words)["body"]


def library_id(root):
    return hashlib.sha256(Path(root).resolve().as_uri().encode()).hexdigest()


def check_library(meta, root):
    if not meta.get("library"):
        raise ValueError("Unbound index. Run 'icm-core index' in the original library first.")
    if meta["library"] != library_id(root):
        raise ValueError("Index belongs to a different library. Choose a separate --state directory and index it.")


def anchors_digest(anchors, backend):
    return hashlib.sha256(json.dumps([schema(backend), list(anchors)], ensure_ascii=False).encode()).hexdigest()


def label_df(records, private=()):
    """Local document frequency of label words over public cards and their folders."""
    cards, folders = {}, {}
    for key, rec in records.items():
        if private and key.startswith(private):
            continue
        folder = rec["path"].rpartition("/")[0]
        for w in words(rec["label"]):
            cards.setdefault(w, set()).add(rec["path"])
            folders.setdefault(w, set()).add(folder)
    public = [r for k, r in records.items() if not (private and k.startswith(private))]
    return {
        "cards": len({r["path"] for r in public}),
        "folders": len({r["path"].rpartition("/")[0] for r in public}),
        "words": {w: [len(cards[w]), len(folders[w])] for w in sorted(cards) if len(folders[w]) >= 2},
    }


def refresh(root, db, encode, backend, *, rules_label="Rules", write_catalogs=True, private=(),
            compiled=None, anchors=(), guard=None):
    """Bring the index in line with the library. ``encode`` may be None (lexical).

    ``compiled`` holds the ``icm.compiled.json`` entries; ``anchors`` the negative
    anchor phrases of the profile (encoded only with a semantic backend).
    """
    if guard is not None:
        db.execute("BEGIN IMMEDIATE")
        guard(db)
    records, catalogs = scan(root, words, rules_label, compiled, check_catalogs=write_catalogs)
    if guard is None:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, digest TEXT, data TEXT, vector BLOB);
        CREATE TABLE IF NOT EXISTS examples(id TEXT PRIMARY KEY, digest TEXT, vector BLOB);
        CREATE TABLE IF NOT EXISTS intents(id TEXT, n INTEGER, text TEXT, vector BLOB, PRIMARY KEY(id, n));
        CREATE TABLE IF NOT EXISTS anchors(n INTEGER PRIMARY KEY, text TEXT, vector BLOB);
        CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(id UNINDEXED,label,body);
        """)
    rules = root_rules(root, records)
    want = digests(records, backend)
    changes = 0
    with db:
        # Claim new or legacy state in the same transaction as the indexed content.
        db.execute("INSERT OR IGNORE INTO meta VALUES('library',?)", (library_id(root),))
        stored = dict(db.execute("SELECT key,value FROM meta"))
        check_library(stored, root)
        if stored.get("backend") not in (None, backend):
            # Vectors from another backend are meaningless here: rebuild.
            for table in ("docs", "examples", "terms", "intents", "anchors"):
                db.execute(f"DELETE FROM {table}")
            db.execute("DELETE FROM meta WHERE key='anchors'")
        db.execute("INSERT OR REPLACE INTO meta VALUES('backend',?)", (backend,))
        db.execute("INSERT OR REPLACE INTO meta VALUES('schema',?)", (schema(backend),))
        db.execute("INSERT OR REPLACE INTO meta VALUES('private',?)", (json.dumps(sorted(private)),))
        db.execute("INSERT OR REPLACE INTO meta VALUES('root_rules',?)", (rules,))
        db.execute("INSERT OR REPLACE INTO meta VALUES('label_df',?)", (json.dumps(label_df(records, private)),))
        previous = dict(db.execute("SELECT id,digest FROM docs"))
        examples = dict(db.execute("SELECT id,digest FROM examples"))
        with_intents = {k for (k,) in db.execute("SELECT DISTINCT id FROM intents")}
        for key in previous.keys() - records.keys():
            for table in ("examples", "docs", "terms", "intents"):
                db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
        anchor_tag = anchors_digest(anchors, backend) if encode is not None else ""
        if stored.get("anchors") != anchor_tag or stored.get("backend") != backend:
            db.execute("DELETE FROM anchors")
            if encode is not None:
                for n, text in enumerate(anchors):
                    db.execute("INSERT INTO anchors VALUES(?,?,?)", (n, text, encode("query: " + text).tobytes()))
            db.execute("INSERT OR REPLACE INTO meta VALUES('anchors',?)", (anchor_tag,))
        for key, row in records.items():
            data = json.dumps(row, ensure_ascii=False)
            digest = want[key]
            # Learn only from dated sections, i.e. validated lessons.
            if encode is not None and re.search(r"\(\d{4}-\d{2}-\d{2}\)$", row["heading"]):
                if examples.get(key) != digest:
                    text = row["body"].partition("\n")[2].strip()
                    db.execute("INSERT OR REPLACE INTO examples VALUES(?,?,?)",
                               (key, digest, encode("query: " + text).tobytes()))
            elif key in examples:
                db.execute("DELETE FROM examples WHERE id=?", (key,))
            if previous.get(key) != digest or (row.get("intents") and key not in with_intents):
                db.execute("DELETE FROM intents WHERE id=?", (key,))
                for n, text in enumerate(row.get("intents", [])):
                    vec = encode("query: " + text).tobytes() if encode is not None else None
                    db.execute("INSERT INTO intents VALUES(?,?,?,?)", (key, n, text, vec))
            if previous.get(key) == digest:
                continue
            vector = encode("passage: " + row["label"] + " " + row["body"]).tobytes() if encode else None
            db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", (key, digest, data, vector))
            db.execute("DELETE FROM terms WHERE id=?", (key,))
            db.execute("INSERT INTO terms VALUES(?,?,?)", (key, row["label"], row["body"]))
            changes += 1
        if guard is not None:
            guard(db)
    written = 0
    if write_catalogs:
        for p, content in catalogs.items():
            if not p.exists() or p.read_text(encoding="utf-8") != content:
                p.write_text(content, encoding="utf-8")
                written += 1
    return {
        "sections": len(records),
        "catalogs": len(catalogs),
        "updated": changes,
        "removed": len(previous.keys() - records.keys()),
        "catalogs_written": written,
        "backend": backend,
    }


def freshness(root, db, backend, rules_label="Rules", compiled=None, anchors=()):
    """Compare the index with the library without writing. Return a dict."""
    records, catalogs = scan(root, words, rules_label, compiled, check_catalogs=False)
    want = digests(records, backend)
    have = dict(db.execute("SELECT id,digest FROM docs"))
    stored = dict(db.execute("SELECT key,value FROM meta")) if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() else {}
    late = sum(have.get(k) != v for k, v in want.items()) + len(have.keys() - want.keys())
    if not records and "root_rules" in stored:
        # Without cards, the root rules live only in meta: an edited root CONTEXT.md is late too.
        late += stored["root_rules"] != parse(Path(root) / "CONTEXT.md", words)["body"]
    stale = sum(p.is_symlink() or not p.is_file() or p.read_text(encoding="utf-8") != s for p, s in catalogs.items())
    anchors_late = backend == "e5" and stored.get("anchors") != anchors_digest(anchors, backend)
    return {"sections": len(want), "late": late, "stale_catalogs": stale, "backend": stored.get("backend"),
            "anchors_late": bool(anchors_late)}
