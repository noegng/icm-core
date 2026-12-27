"""SQLite index: sections, optional vectors, lessons and an FTS5 table."""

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


def connect(path, *, read_only=False):
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Index and state directory must not be symlinks. Choose a separate --state directory.")
    if read_only:
        if not path.is_file():
            raise FileNotFoundError(f"Index missing: {path}. Run `icm-core index` first.")
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)  # escapes ? # %
        db.execute("PRAGMA query_only=ON")
        return db
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return sqlite3.connect(path)


def digests(records, backend):
    tag = schema(backend)
    return {
        k: hashlib.sha256((tag + json.dumps(r, ensure_ascii=False)).encode()).hexdigest()
        for k, r in records.items()
    }


def library_id(root):
    return hashlib.sha256(Path(root).resolve().as_uri().encode()).hexdigest()


def check_library(meta, root):
    if not meta.get("library"):
        raise ValueError("Unbound index. Run 'icm-core index' in the original library first.")
    if meta["library"] != library_id(root):
        raise ValueError("Index belongs to a different library. Choose a separate --state directory and index it.")


def refresh(root, db, encode, backend, *, rules_label="Rules", write_catalogs=True, private=()):
    """Bring the index in line with the library. ``encode`` may be None (lexical)."""
    records, catalogs = scan(root, words, rules_label)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, digest TEXT, data TEXT, vector BLOB);
    CREATE TABLE IF NOT EXISTS examples(id TEXT PRIMARY KEY, digest TEXT, vector BLOB);
    CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(id UNINDEXED,label,body);
    """)
    root_rules = (next(iter(records.values()))["parents"][0][1] if records
                  else parse(Path(root) / "CONTEXT.md", words)["body"])
    want = digests(records, backend)
    changes = 0
    with db:
        # Claim new or legacy state in the same transaction as the indexed content.
        db.execute("INSERT OR IGNORE INTO meta VALUES('library',?)", (library_id(root),))
        stored = dict(db.execute("SELECT key,value FROM meta"))
        check_library(stored, root)
        if stored.get("backend") not in (None, backend):
            # Vectors from another backend are meaningless here: rebuild.
            for table in ("docs", "examples", "terms"):
                db.execute(f"DELETE FROM {table}")
        db.execute("INSERT OR REPLACE INTO meta VALUES('backend',?)", (backend,))
        db.execute("INSERT OR REPLACE INTO meta VALUES('schema',?)", (schema(backend),))
        db.execute("INSERT OR REPLACE INTO meta VALUES('private',?)", (json.dumps(sorted(private)),))
        db.execute("INSERT OR REPLACE INTO meta VALUES('root_rules',?)", (root_rules,))
        previous = dict(db.execute("SELECT id,digest FROM docs"))
        examples = dict(db.execute("SELECT id,digest FROM examples"))
        for key in previous.keys() - records.keys():
            for table in ("examples", "docs", "terms"):
                db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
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
            if previous.get(key) == digest:
                continue
            vector = encode("passage: " + row["label"] + " " + row["body"]).tobytes() if encode else None
            db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", (key, digest, data, vector))
            db.execute("DELETE FROM terms WHERE id=?", (key,))
            db.execute("INSERT INTO terms VALUES(?,?,?)", (key, row["label"], row["body"]))
            changes += 1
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


def freshness(root, db, backend, rules_label="Rules"):
    """Compare the index with the library without writing. Return a dict."""
    records, catalogs = scan(root, words, rules_label)
    want = digests(records, backend)
    have = dict(db.execute("SELECT id,digest FROM docs"))
    stored = dict(db.execute("SELECT key,value FROM meta")) if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() else {}
    late = sum(have.get(k) != v for k, v in want.items()) + len(have.keys() - want.keys())
    if not records and "root_rules" in stored:
        # Without cards, the root rules live only in meta: an edited root CONTEXT.md is late too.
        late += stored["root_rules"] != parse(Path(root) / "CONTEXT.md", words)["body"]
    stale = sum(not p.exists() or p.read_text(encoding="utf-8") != s for p, s in catalogs.items())
    return {"sections": len(want), "late": late, "stale_catalogs": stale, "backend": stored.get("backend")}
