"""Automatic maintenance for one request. Never write Markdown or change access policy."""

import errno
import json
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager

from . import backends, store
from .library import scan
from .text import words

REPAIR = ("Rules unavailable. Check access and run icm-core check locally. For a damaged cache, "
          "choose a fresh --state and run icm-core index --no-catalogs.")
RETRY = "Rules changed during the request. Retry before acting."
RESTART = "Profile or private prefixes changed. Check access, run icm-core index --no-catalogs and restart the client."


class Unavailable(ValueError):
    """Only fixed, public diagnostics may cross a client boundary."""


class UnsafeState(Unavailable):
    """The cache cannot be used with this library at all."""


@contextmanager
def safe_errors():
    try:
        yield
    except Unavailable:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError) as exc:
        if isinstance(exc, sqlite3.OperationalError) and getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise Unavailable("Index busy. Retry before acting.") from None
        raise Unavailable(REPAIR) from None


def current(session, db, backend):
    """Compare actual content, including inherited rules, even if file stats didn't change."""
    records, _ = scan(session.library, words, compiled=session.compiled(), check_catalogs=False)
    root = store.root_rules(session.library, records)
    meta = dict(db.execute("SELECT key,value FROM meta"))
    if meta.get("schema") != store.schema(backend):
        raise Unavailable(REPAIR)
    expected = store.digests(records, backend)
    have = {}
    for key, digest, data in db.execute("SELECT id,digest,data FROM docs"):
        if store.digest(data, backend) != digest:
            raise Unavailable(REPAIR)
        have[key] = digest
    if have != expected or meta.get("root_rules") != root:
        return False
    if backend == "e5" and meta.get("anchors") != store.anchors_digest(session.profile.anchors, backend):
        return False
    # Derived text can affect ranking, suggestions and explanations even when
    # the main records are intact. An inconsistent cache needs explicit repair.
    if json.loads(meta.get("label_df", "null")) != store.label_df(records, session.profile.private):
        raise Unavailable(REPAIR)
    expected_intents = {(key, n): text for key, row in records.items()
                        for n, text in enumerate(row.get("intents", []))}
    intents = {(key, n): text for key, n, text in db.execute("SELECT id,n,text FROM intents")}
    if intents != expected_intents:
        raise Unavailable(REPAIR)
    seen = set()
    for key, label, body in db.execute("SELECT id,label,body FROM terms"):
        if (key in seen or key not in records or label != records[key]["label"]
                or body != records[key]["body"]):
            raise Unavailable(REPAIR)
        seen.add(key)
    if seen != records.keys():
        raise Unavailable(REPAIR)
    return True


def _snapshot(session):
    db = store.connect(session.index_path, read_only=True)
    try:
        db.execute("BEGIN")
        return db, session.stored_backend(db)
    except Exception:
        db.close()
        raise


def _refresh(session, db, backend, *, guard=None):
    store.refresh(session.library, db, session.encoder_for(backend), backend,
                  write_catalogs=False, private=session.profile.private,
                  compiled=session.compiled(), anchors=session.profile.anchors, guard=guard)


def _memory(session, backend, source=None):
    """Reuse unchanged vectors when possible. All writes stay in a private SQLite copy."""
    db = sqlite3.connect(":memory:")
    try:
        if source is not None:
            source.backup(db)
        _refresh(session, db, backend)
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        session.require_current(db)
        return db, backend
    except Exception:
        db.close()
        raise


def _create(session, backend):
    """Publish a complete first index without replacing another creator's file."""
    session.state.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=session.state, prefix=".building-") as directory:
        path = os.path.join(directory, "index.sqlite")
        with closing(sqlite3.connect(path)) as db:
            _refresh(session, db, backend)
            session.require_current(db)
        os.chmod(path, 0o600)
        try:
            os.link(path, session.index_path)
        except FileExistsError:
            pass  # The winner must pass the same checks as any other existing index.


def open_current(session, initial_backend):
    """Return a checked read transaction. No stale fallback after a failed update."""
    path = session.index_path
    session.temporary = False
    with safe_errors():
        if path.is_symlink() or path.parent.is_symlink():
            raise UnsafeState("Index or state symlink refused. Choose a separate --state directory.")
        if not path.exists():
            session._check_profile()
            if session.read_only:
                raise Unavailable("Index missing. Run icm-core index --no-catalogs outside the client.")
            backend = initial_backend(session.requested_backend)
            try:
                _create(session, backend)
            except OSError as exc:
                if exc.errno not in (errno.EROFS, errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.ENOSYS):
                    raise
                if path.exists():
                    raise Unavailable(RETRY) from None
                session.temporary = True
                return _memory(session, backend)
        db, backend = _snapshot(session)
        try:
            if current(session, db, backend):
                session._check_profile()
                return db, backend
        except Exception:
            db.close()
            raise
        with closing(db):
            if backend == "e5" and not backends.e5_available():
                return _memory(session, "lexical")
            if session.read_only or not os.access(path, os.W_OK) or not os.access(path.parent, os.W_OK):
                return _memory(session, backend, db)

        def guard(writer):
            # Recheck ownership and policy after acquiring the SQLite write lock.
            if session.stored_backend(writer) != backend:
                raise Unavailable(RETRY)

        with closing(store.connect(path, existing=True)) as writer:
            _refresh(session, writer, backend, guard=guard)
        db, backend = _snapshot(session)
        try:
            session.require_current(db)
            return db, backend
        except Exception:
            db.close()
            raise
