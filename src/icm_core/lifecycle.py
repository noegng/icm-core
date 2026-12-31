"""Lifecycle of a card: status, validity window, scope and links to what replaced it.

Every field is optional front matter, on a card or on a folder's ``CONTEXT.md``
(inherited by the cards below). A card without any of them behaves exactly as
before: it stays eligible and is reported as *undeclared*, never dropped.

``View`` decides which cards exist for one request. The router is built from the
eligible cards only, so ranking, pins, commands, intents, the fallback stage and
the menu cannot reach a card the view left out. Private prefixes are handled
separately and always win, even when history is requested.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import unquote

from .text import fold

STATUSES = ("active", "superseded", "rejected", "archived")
RETIRED = frozenset(STATUSES[1:])
SELECTIONS = ("off", "archive", "dated")
DATES = ("valid_from", "valid_until", "review_by")
LISTS = ("applies_to", "supersedes", "depends_on")
FIELDS = ("status", *DATES, "superseded_by", *LISTS)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def iso_date(value):
    """Return ``value`` if it is a real YYYY-MM-DD date, else None."""
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return None
    try:
        date.fromisoformat(value)
    except ValueError:
        return None
    return value


def library_path(value):
    """``value`` as a plain path from the library root, or None when it is not one.

    Private prefixes are compared with these paths, so a spelling such as
    ``./personal/x.md`` must not survive.
    """
    if not isinstance(value, str) or "\\" in value or ":" in value or value.strip().startswith("/"):
        return None
    parts = [p for p in value.strip().split("/") if p not in ("", ".")]
    return "/".join(parts) if parts and ".." not in parts else None


def is_private(path, private):
    """Whether a declared path falls under a private prefix, on any file system.

    Folders are often case-insensitive and links percent-encoded: hiding one path too
    many is safer than naming a private one.
    """
    target = library_path(unquote(path))
    if target is None:
        return bool(private)
    return f"{fold(target)}/".startswith(tuple(fold(p) for p in private)) if private else False


def today():
    return date.today().isoformat()


def parse(meta):
    """Read the lifecycle fields of a front matter dict. Return {} when there is none.

    A value Core does not understand (``status: draft`` from another tool, an
    impossible date) never hides the card and never breaks the index: the field is
    ignored and named in ``problems``, which ``check`` and ``doctor --coverage`` report.
    """
    out, problems = {}, []
    for name in FIELDS:
        value = meta.get(name)
        if value is None:
            continue
        if name == "status":
            good = value.strip().casefold() if isinstance(value, str) else None
            good = good if good in STATUSES else None
        elif name in DATES:
            good = iso_date(value)
        elif name == "superseded_by":
            good = library_path(value)
        else:
            items = [value] if isinstance(value, str) else value
            good = items if (isinstance(items, list) and items
                             and all(isinstance(v, str) and v.strip() for v in items)) else None
            if good and name != "applies_to":
                paths = [library_path(v) for v in good]
                good = paths if all(paths) else None
        if good is None:
            problems.append(name)
        else:
            out[name] = good
    if out.get("valid_from", "") > out.get("valid_until", "9999-12-31"):
        # An impossible window would hide the card at every date.
        del out["valid_from"], out["valid_until"]
        problems += ["valid_from", "valid_until"]
    if problems:
        out["problems"] = problems
    return out


def inherit(folder, own):
    """Combine a folder's lifecycle with a card's: the more restrictive one applies.

    A card moved under a retired folder is retired even if its own header still
    says ``active``. Windows intersect. The nearest ``applies_to`` and ``review_by`` win.
    Links between cards and parsing problems are never inherited.
    """
    out = dict(own)
    if folder.get("status") in RETIRED and own.get("status") not in RETIRED:
        out["status"] = folder["status"]
        if own.get("status") == "active":
            out["overridden"] = True  # reported by doctor --coverage
    elif "status" in folder:
        out.setdefault("status", folder["status"])
    for name, pick in (("valid_from", max), ("valid_until", min)):
        if name in folder:
            out[name] = pick(folder[name], own.get(name, folder[name]))
    for name in ("review_by", "applies_to"):
        if name in folder:
            out.setdefault(name, folder[name])
    return out


def overlap(one, other):
    """Whether two validity windows share a day."""
    def empty(window):
        start = window.get("valid_from") or ""
        end = window.get("valid_until") or ""
        return bool(start) and bool(end) and start > end

    if empty(one) or empty(other):
        return False

    return ((one.get("valid_from") or "") <= (other.get("valid_until") or "9999-12-31")
            and (other.get("valid_from") or "") <= (one.get("valid_until") or "9999-12-31"))


def retired(doc):
    return doc.get("lifecycle", {}).get("status") in RETIRED


def _scope(text):
    return " ".join(fold(text).split())


@dataclass(frozen=True)
class View:
    """What one request is allowed to see. Pure: the same view gives the same answer on any day."""

    selection: str = "dated"
    as_of: str = field(default_factory=today)
    point_in_time: bool = False  # as_of was asked for, not just "today"
    history: bool = False
    scopes: tuple = ()

    def __post_init__(self):
        if self.selection not in SELECTIONS:
            raise ValueError(f"lifecycle selection must be one of {list(SELECTIONS)}")
        if iso_date(self.as_of) is None:
            raise ValueError("as-of must be a YYYY-MM-DD date")

    def reason(self, life):
        """Why a card is left out, or None when it is eligible."""
        if not life or self.selection == "off":
            return None
        if self.scopes and "applies_to" in life:
            if not {_scope(s) for s in self.scopes} & {_scope(s) for s in life["applies_to"]}:
                return "out_of_scope"
        return None if self.history else self.stale(life)

    def in_window(self, life):
        return life.get("valid_from", "") <= self.as_of <= life.get("valid_until", "9999-12-31")

    def stale(self, life):
        """Why a card is not current, whether or not history was asked for."""
        if self.selection == "off":
            return None
        status, until = life.get("status"), life.get("valid_until")
        if status in RETIRED:
            # A rule replaced since then was in force on a past date, if its window says so.
            covered = self.point_in_time and status != "rejected" and until and self.as_of <= until
            if not covered:
                return status
        if self.selection == "dated":
            if self.as_of < life.get("valid_from", ""):
                return "not_yet_valid"
            if until and self.as_of > until:
                return "expired"
        return None

    def withheld(self, docs):
        """Map the id of every card section this view leaves out to its reason."""
        found = ((k, self.reason(d.get("lifecycle"))) for k, d in docs.items())
        return {k: why for k, why in found if why}

    def note(self, life, private=()):
        """Text added to a served card's heading. Empty for an ordinary current card."""
        if not life or self.selection == "off":
            return ""
        parts, stale = [], self.stale(life)
        if stale:
            until = life.get("valid_until")
            when = f"valid from {life['valid_from']}" if stale == "not_yet_valid" else until and f"valid until {until}"
            parts += [f"HISTORY, not in force: {stale.replace('_', ' ')}", when, successor(life, private, "replaced by ")]
        elif life.get("status") in RETIRED:
            parts.append(f"in force on {self.as_of}, {life['status']} since")
        if "applies_to" in life and not self.scopes:
            parts.append("applies only to " + ", ".join(life["applies_to"]))
        if not stale and self.selection == "dated" and life.get("review_by", "9999") < self.as_of:
            parts.append(f"review due since {life['review_by']}, verify first")
        parts = [p for p in parts if p]
        return f" [{' · '.join(parts)}]" if parts else ""

    def describe(self):
        return {"selection": self.selection, "as_of": self.as_of, "point_in_time": self.point_in_time,
                "history": self.history, "scopes": list(self.scopes)}


def successor(life, private=(), prefix=""):
    """The replacement a caller may know about. A private one is not named."""
    target = life.get("superseded_by")
    return prefix + target if target and not is_private(target, private) else ""


def public(life, view, private=()):
    """The lifecycle block of a search, read or route result."""
    out = {k: life[k] for k in ("status", *DATES, "applies_to") if k in life}
    if successor(life, private):
        out["superseded_by"] = life["superseded_by"]
    return {**out, "current": view.stale(life) is None}
