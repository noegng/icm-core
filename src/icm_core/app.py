"""Resolve where the library, its index and its profile live, and build a router.

Resolution order for the library: ``--library``, ``$ICM_LIBRARY``, the
``library`` key of ``$XDG_CONFIG_HOME/icm-core/config.toml``, then the current
folder if it holds a ``CONTEXT.md``. Private content therefore never has to
live inside ICM Core: point Core at it.
"""

import json
import os
import tomllib
from collections import Counter
from contextlib import closing
from copy import copy
from pathlib import Path

from . import backends, enrich, lifecycle, maintenance, receipt, store
from .engine import Router
from .profile import load as load_profile


class SetupError(ValueError):
    pass


class MissingLibrary(SetupError):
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
    except tomllib.TOMLDecodeError:
        raise SetupError("Invalid local configuration. Check config.toml.") from None
    unknown = set(data) - {"library", "state", "backend"}
    if unknown:
        raise SetupError("Unknown configuration option. Check config.toml.")
    return data


def resolve_library(arg=None):
    value = arg or os.environ.get("ICM_LIBRARY") or read_config().get("library")
    if value:
        path = Path(value).expanduser().resolve()
        if not (path / "CONTEXT.md").is_file():
            error = MissingLibrary if path.is_dir() else SetupError
            raise error("No CONTEXT.md in this folder. Check --library or run icm-core init DIR in a new folder.")
        return path
    cwd = Path.cwd()
    if (cwd / "CONTEXT.md").is_file():
        return cwd.resolve()
    raise MissingLibrary("No library. Pass --library DIR, set ICM_LIBRARY, or run `icm-core init DIR`.")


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
        self.read_only = False
        self.temporary = False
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
        with maintenance.safe_errors():
            if self.profile.settings != load_profile(self.library).settings:
                raise maintenance.Unavailable(maintenance.RESTART)

    def stored_backend(self, db):
        self._check_profile()
        meta = dict(db.execute("SELECT key,value FROM meta"))
        try:
            store.check_library(meta, self.library)
        except ValueError as exc:
            raise maintenance.UnsafeState(str(exc)) from None
        if meta.get("private") != json.dumps(sorted(self.profile.private)):
            raise maintenance.Unavailable(maintenance.RESTART)
        if meta.get("backend") not in {"lexical", "e5"}:
            raise SetupError("Unknown index backend. Run 'icm-core index'.")
        return meta["backend"]

    def view(self, *, history=False, as_of=None, scopes=()):
        """The lifecycle view of one request. An explicit date always applies the windows."""
        selection = "dated" if as_of else self.profile.lifecycle["selection"]
        return lifecycle.View(selection, as_of or lifecycle.today(), bool(as_of), history, tuple(scopes))

    def reader(self):
        """Use a private working copy for maintenance in clients and diagnostics."""
        if self.read_only:
            return self
        session = copy(self)
        session.read_only = True
        return session

    def open_index(self):
        return maintenance.open_current(self, resolve_backend)

    def require_current(self, db):
        """Check again before releasing a result that may have taken time to compute."""
        with maintenance.safe_errors():
            if not maintenance.current(self, db, self.stored_backend(db)):
                raise maintenance.Unavailable(maintenance.RETRY)
            self._check_profile()

    def open_router(self, with_fallback=False, view=None):
        """Prepare a fresh read snapshot and return (db, router, backend).

        Only routing asks for the optional second stage; search, reads and lints never build it.
        """
        db, backend = self.open_index()
        try:
            if backend == "e5" and not backends.e5_available():
                backend = "lexical"  # vectors are ignored; lexical evidence still works
            stage = self.fallback() if with_fallback else None
            return db, Router(db, self.encoder_for(backend), self.profile, fallback=stage,
                              view=view or self.view()), backend
        except Exception:
            db.close()
            raise

    def fallback(self):
        """The optional second stage for uncertain clauses, built from the profile."""
        if self._fallback is False:
            from .fallback import build
            self._fallback = build(self.profile.fallback, self.library,
                                   explicit=getattr(self.profile, "fallback_explicit", ()))
        return self._fallback

    def route(self, query, budget=None, include_private=False, *, history=False, as_of=None, scopes=(),
              explain=False, withheld=True, view=None, include_sources=False):
        """Route one request. ``withheld`` also names the retired cards that would have answered."""
        view = view or self.view(history=history, as_of=as_of, scopes=scopes)
        return self._route(query, budget, include_private, view, explain, withheld, include_sources=include_sources)[0]

    def _route(self, query, budget, include_private, view, explain, withheld, digest=False, include_sources=False):
        """Return (result, index digest). Both come from the same snapshot of the index."""
        parts = query.split(maxsplit=1) if query else []
        head = parts[0] if parts else ""
        db, router, backend = self.open_router(with_fallback=(head != "/help"), view=view)
        with closing(db):
            exclude = () if include_private else self.profile.private
            clauses = [] if explain else None
            result = router.route(query, budget or self.profile.budget, self.count, exclude=exclude,
                                  explain=clauses, include_sources=include_sources)
            if withheld and router.withheld and not result.get("blocked"):
                found = self._withheld(db, router, query, exclude)
                if found:
                    result["withheld"] = found
            self.require_current(db)
            index = receipt.index_digest(db) if digest else None
            if explain and not result.get("blocked"):
                left = Counter(why for k, why in router.withheld.items() if not (exclude and k.startswith(exclude)))
                result["explain"] = {"view": view.describe(), "sections_considered": sum(
                    not (exclude and k.startswith(exclude)) for k in router.docs),
                    "sections_withheld": dict(sorted(left.items())), "clauses": clauses}
        result["backend"] = backend
        result["token_counter"] = self.counter_name
        return result, index

    def _withheld(self, db, router, query, exclude):
        """Cards left out by the lifecycle view that this request would have selected.

        They go through the same private, negation and trigger rules as any card, and only
        their ids and reasons are returned: the caller has to ask for history to read them.
        """
        shadow = Router(db, router.encode, self.profile, view=router.view, left_out=True,
                        withheld_exclude=exclude)
        chosen = shadow.route(query, 1, lambda text: 0, exclude=exclude)["selection"]
        out = []
        for key in dict.fromkeys(item["id"] for item in chosen):
            entry = {"id": key, "reason": router.withheld[key]}
            if target := lifecycle.successor(shadow.docs[key]["lifecycle"], exclude):
                entry["superseded_by"] = target
            out.append(entry)
        return out

    def options(self, budget=None, include_private=False, history=False, as_of=None, scopes=()):
        """The explicit options a receipt stores. The date is always written down: replay needs it."""
        return {"budget": budget or self.profile.budget, "as_of": as_of or lifecycle.today(),
                "point_in_time": bool(as_of), "history": history, "scopes": list(scopes),
                "include_private": include_private}

    def receipt(self, query, options, with_request=False):
        """Route under the stored options and describe the decision (see ``receipt.py``)."""
        return self.route_with_receipt(query, options, with_request)[1]

    def route_with_receipt(self, query, options, with_request=False, explain=False):
        """Return (result, receipt) from a single routing: same day, same index, same second stage."""
        selection = "dated" if options["point_in_time"] else self.profile.lifecycle["selection"]
        view = lifecycle.View(selection, options["as_of"], options["point_in_time"], options["history"],
                              tuple(options["scopes"]))
        result, index = self._route(query, options["budget"], options["include_private"], view, explain, True, digest=True)
        return result, receipt.make(
            result, options, engine=receipt.engine_digest(), index=index, private=self.profile.private,
            profile=getattr(self.profile, "digest", "defaults"), request=query if with_request else None)
