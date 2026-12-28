"""Resolve where the library, its index and its profile live, and build a router.

Resolution order for the library: ``--library``, ``$ICM_LIBRARY``, the
``library`` key of ``$XDG_CONFIG_HOME/icm-core/config.toml``, then the current
folder if it holds a ``CONTEXT.md``. Private content therefore never has to
live inside ICM Core: point Core at it.
"""

import json
import os
import tomllib
from contextlib import closing
from pathlib import Path

from . import backends, enrich, store
from .engine import Router
from .profile import load as load_profile


class SetupError(ValueError):
    pass


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "icm-core" / "config.toml"


def read_config():
    path = config_path()
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise SetupError(f"{path}: {exc}") from None
    unknown = set(data) - {"library", "state", "backend"}
    if unknown:
        raise SetupError(f"{path}: unknown keys {sorted(unknown)}")
    return data


def resolve_library(arg=None):
    candidates = [arg, os.environ.get("ICM_LIBRARY"), read_config().get("library")]
    for value in candidates:
        if value:
            path = Path(value).expanduser().resolve()
            if not (path / "CONTEXT.md").is_file():
                raise SetupError(f"No CONTEXT.md in {path}: not an ICM library.")
            return path
    cwd = Path.cwd()
    if (cwd / "CONTEXT.md").is_file():
        return cwd.resolve()
    raise SetupError("No library. Pass --library DIR, set ICM_LIBRARY, or run `icm-core init DIR`.")


def resolve_state(library, arg=None):
    value = arg or os.environ.get("ICM_STATE") or read_config().get("state")
    return Path(value).expanduser().absolute() if value else Path(library) / ".icm"


def resolve_backend(arg=None):
    value = arg or os.environ.get("ICM_BACKEND") or read_config().get("backend") or "auto"
    if value not in {"auto", "e5", "lexical"}:
        raise SetupError(f"Unknown backend {value!r}: choose auto, e5 or lexical.")
    if value == "auto":
        return "e5" if backends.e5_available() else "lexical"
    if value == "e5" and not backends.e5_available():
        raise SetupError("E5 backend unavailable: install the `e5` extra and run `icm-core setup-model`.")
    return value


class Session:
    """A library, its profile, its index and the matching encoder."""

    def __init__(self, library=None, state=None, backend=None):
        self.library = resolve_library(library)
        self.state = resolve_state(self.library, state)
        self.index_path = self.state / "index.sqlite"
        self.profile = load_profile(self.library)
        self.requested_backend = backend
        self._encoder = None
        self._count = None
        self._fallback = False  # not built yet (None means "no stage")

    def encoder_for(self, backend):
        if backend == "lexical":
            return None
        if self._encoder is None:
            self._encoder = backends.E5()
        return self._encoder

    @property
    def count(self):
        if self._count is None:
            self._count = backends.counter()
        return self._count[0]

    @property
    def counter_name(self):
        self.count  # load on demand
        return self._count[1]

    def index(self, write_catalogs=True):
        self._check_profile()
        backend = resolve_backend(self.requested_backend)
        encoder = self.encoder_for(backend)
        compiled = self.compiled()
        with closing(store.connect(self.index_path)) as db:
            return store.refresh(self.library, db, encoder, backend,
                                 rules_label=self.profile.messages["rules_label"],
                                 write_catalogs=write_catalogs, private=self.profile.private,
                                 compiled=compiled, anchors=self.profile.anchors)

    def compiled(self):
        """Entries of the library's icm.compiled.json ({} when absent)."""
        return enrich.load(self.library / self.profile.compiled)

    def freshness(self, db):
        return store.freshness(self.library, db, self.stored_backend(db), self.profile.messages["rules_label"],
                               self.compiled(), self.profile.anchors)

    def _check_profile(self):
        if self.profile.private != load_profile(self.library).private:
            raise SetupError("The private prefixes changed. Reindex and restart this session.")

    def stored_backend(self, db):
        self._check_profile()
        meta = dict(db.execute("SELECT key,value FROM meta"))
        store.check_library(meta, self.library)
        if meta.get("private") != json.dumps(sorted(self.profile.private)):
            raise SetupError("The private prefixes differ from the index. Check icm.toml and run 'icm-core index'.")
        if meta.get("backend") not in {"lexical", "e5"}:
            raise SetupError("Unknown index backend. Run 'icm-core index'.")
        return meta["backend"]

    def open_router(self, with_fallback=False):
        """Open the index read-only and return (db, router, backend).

        Only routing asks for the optional second stage; search, reads and lints never build it.
        """
        db = store.connect(self.index_path, read_only=True)
        try:
            db.execute("BEGIN")  # Keep policy checks and every subsequent read on the same snapshot.
            backend = self.stored_backend(db)
            if backend == "e5" and not backends.e5_available():
                backend = "lexical"  # vectors are ignored; lexical evidence still works
            stage = self.fallback() if with_fallback else None
            return db, Router(db, self.encoder_for(backend), self.profile, fallback=stage), backend
        except Exception:
            db.close()
            raise

    def fallback(self):
        """The optional second stage for uncertain clauses, built from the profile."""
        if self._fallback is False:
            from .fallback import build
            self._fallback = build(self.profile.fallback, self.library)
        return self._fallback

    def route(self, query, budget=None, include_private=False):
        db, router, backend = self.open_router(with_fallback=True)
        with closing(db):
            exclude = () if include_private else self.profile.private
            result = router.route(query, budget or self.profile.budget, self.count, exclude=exclude)
        result["backend"] = backend
        result["token_counter"] = self.counter_name
        return result
