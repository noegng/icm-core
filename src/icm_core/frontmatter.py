"""A small, strict front matter reader (standard library only).

ICM cards use a flat YAML header: scalar values and lists of strings. This
module reads exactly that subset and refuses anything else with the line
number, instead of guessing. Plain scalars follow YAML 1.1 resolution for
null, booleans and numbers, like ``yaml.safe_load``, so a value such as
``description: yes`` is still rejected later as "not a string".
"""

import json
import re

_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s+(.*?))?\s*$")
_ITEM = re.compile(r"^(\s+)-(?:\s+(.*?))?\s*$|^-(?:\s+(.*?))?\s*$")
_NULL = {"", "~", "null", "Null", "NULL"}
_TRUE = {"y", "Y", "yes", "Yes", "YES", "true", "True", "TRUE", "on", "On", "ON"}
_FALSE = {"n", "N", "no", "No", "NO", "false", "False", "FALSE", "off", "Off", "OFF"}
_INT = re.compile(r"^[-+]?(?:0|[1-9][0-9_]*)$")
_FLOAT = re.compile(r"^[-+]?(?:[0-9][0-9_]*)?\.[0-9_]+(?:[eE][-+][0-9]+)?$")


class FrontMatterError(ValueError):
    pass


def _plain(text, line):
    text = _strip_comment(text).strip()
    if text.startswith(("&", "*", "!", "|", ">", "{", "%", "@", "`")):
        raise FrontMatterError(f"line {line}: unsupported YAML syntax {text[:12]!r}")
    if text in _NULL:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    if _INT.match(text):
        return int(text.replace("_", ""))
    if _FLOAT.match(text):
        return float(text.replace("_", ""))
    if ": " in text or text.endswith(":"):
        raise FrontMatterError(f"line {line}: nested mappings are not supported")
    return text


def _strip_comment(text):
    match = re.search(r"\s#", text)
    return text[: match.start()] if match else text


def _quoted(text, line):
    """Read one quoted scalar at the start of ``text``. Return (value, rest)."""
    quote = text[0]
    if quote == "'":
        i, out = 1, []
        while i < len(text):
            if text[i] == "'":
                if text[i + 1 : i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out), text[i + 1 :]
            out.append(text[i])
            i += 1
        raise FrontMatterError(f"line {line}: unterminated single-quoted string")
    i = 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == '"':
            raw = text[: i + 1]
            try:
                return json.loads(raw), text[i + 1 :]
            except json.JSONDecodeError:
                raise FrontMatterError(f"line {line}: unsupported escape in {raw[:40]!r}") from None
        i += 1
    raise FrontMatterError(f"line {line}: unterminated double-quoted string")


def _scalar(text, line):
    text = text.strip()
    if text[:1] in ("'", '"'):
        value, rest = _quoted(text, line)
        if _strip_comment(rest).strip():
            raise FrontMatterError(f"line {line}: unexpected text after a quoted value")
        return value
    return _plain(text, line)


def _flow(text, line):
    """Read ``[a, "b # c", 'd']`` followed by an optional comment. Quotes are read before
    comments, so a ``#`` inside a quoted item is kept, as YAML does. Empty lists and
    trailing commas are allowed, but a missing entry such as ``[a,,b]`` is rejected."""
    body = text.strip()[1:].lstrip()
    items = []
    while True:
        if body.startswith("]"):
            rest = body[1:]
            break
        if not body:
            raise FrontMatterError(f"line {line}: flow lists must open and close on one line")
        if body[0] in ("'", '"'):
            value, body = _quoted(body, line)
            body = body.lstrip()
        else:
            cut = min((i for i in (body.find(","), body.find("]")) if i >= 0), default=-1)
            if cut < 0:
                raise FrontMatterError(f"line {line}: flow lists must open and close on one line")
            chunk, body = body[:cut], body[cut:]
            if not chunk.strip():
                raise FrontMatterError(f"line {line}: missing entry in flow list")
            if "[" in chunk or re.search(r"(^|\s)#", chunk):
                raise FrontMatterError(f"line {line}: nested lists or comments inside a flow list are not supported")
            value = _plain(chunk, line)
        items.append(value)
        if body.startswith(","):
            body = body[1:].lstrip()
        elif not body.startswith("]"):
            raise FrontMatterError(f"line {line}: expected ',' in flow list")
    if _strip_comment(rest).strip():
        raise FrontMatterError(f"line {line}: unexpected text after a flow list")
    return items


def loads(header):
    """Parse a front matter block (without the ``---`` fences) into a dict."""
    data, key, pending_list = {}, None, False
    for number, raw in enumerate(header.splitlines(), start=1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise FrontMatterError(f"line {number}: tabs are not allowed for indentation")
        item = _ITEM.match(raw)
        if item and key is not None and pending_list:
            value = item.group(2) if item.group(2) is not None else item.group(3)
            if value is None:
                data[key].append(None)
            elif value.startswith("["):
                raise FrontMatterError(f"line {number}: nested lists are not supported")
            else:
                data[key].append(_scalar(value, number))
            continue
        if raw[:1].isspace():
            raise FrontMatterError(f"line {number}: unexpected indentation")
        match = _KEY.match(raw)
        if not match:
            raise FrontMatterError(f"line {number}: expected 'key: value'")
        key, value = match.group(1), match.group(2) or ""
        if key in data:
            raise FrontMatterError(f"line {number}: duplicate key {key!r}")
        pending_list = False
        if not _strip_comment(value).strip():
            data[key] = []
            pending_list = True
        elif value.startswith("["):
            data[key] = _flow(value, number)
        else:
            data[key] = _scalar(value, number)
    # An empty key with no list items is null, as in YAML.
    for name, value in data.items():
        if value == [] and _declared_empty(header, name):
            data[name] = None
    return data


def _declared_empty(header, name):
    lines = header.splitlines()
    for i, raw in enumerate(lines):
        if re.match(rf"^{re.escape(name)}:\s*(?:#.*)?$", raw):
            for nxt in lines[i + 1 :]:
                if not nxt.strip() or nxt.lstrip().startswith("#"):
                    continue
                return not _ITEM.match(nxt)
            return True
    return False


def split(text, source="document"):
    """Return (meta, body) for a Markdown document with optional front matter."""
    if text.startswith("---\r\n"):
        text = text.replace("\r\n", "\n")  # files checked out with Windows line endings
    if not text.startswith("---\n"):
        return {}, text
    if text.endswith("\n---"):
        text += "\n"  # closing fence on the last line, without a final newline
    if text[4:].startswith("---\n"):
        return {}, text[8:]  # empty header
    header, sep, body = text[4:].partition("\n---\n")
    if not sep:
        raise FrontMatterError(f"{source}: unclosed front matter")
    try:
        meta = loads(header)
    except FrontMatterError as exc:
        raise FrontMatterError(f"{source}: {exc}") from None
    return meta, body
