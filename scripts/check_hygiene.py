#!/usr/bin/env python3
"""Fail if the tree contains personal paths, e-mail addresses, keys, caches or logs.

Generic checks meant for CI. Usage: check_hygiene.py [ROOT] (default: repository root).
"""

import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".icm", ".venv", "build", "dist"}
BAD_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".log", ".pyc", ".jsonl", ".env", ".pem", ".key", ".p12",
                ".ipynb", ".gguf", ".onnx", ".safetensors", ".bak", ".ds_store"}
PATTERNS = {
    "home path": re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+|\b[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s]+"),
    "e-mail": re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|test)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "token": re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
                        r"AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|hf_[A-Za-z0-9]{30,}|AIza[0-9A-Za-z_-]{35})"),
    "assigned secret": re.compile(r"(?i)\b(?:api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"),
}
# PNG images are the one binary format admitted, and only when they hold pixels and
# nothing else: no text, EXIF, ICC or timestamp chunk that could carry a name or a path.
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
PNG_MAX_BYTES = 1_000_000
ALLOW = {"home path": {"scripts/check_hygiene.py"}, "token": {"scripts/check_hygiene.py"},
         "private key": {"scripts/check_hygiene.py"}, "assigned secret": {"scripts/check_hygiene.py"}}


def png_problem(data):
    """Why this PNG is refused, or None if it only holds image data."""
    if len(data) > PNG_MAX_BYTES:
        return f"PNG over {PNG_MAX_BYTES} bytes"
    if not data.startswith(PNG_SIGNATURE):
        return "not a PNG file"
    pos, seen = len(PNG_SIGNATURE), []
    while pos + 8 <= len(data):
        size, kind = int.from_bytes(data[pos:pos + 4], "big"), data[pos + 4:pos + 8]
        if kind not in PNG_CHUNKS:
            return f"PNG metadata chunk {kind.decode('latin-1')!r} (strip it)"
        seen.append(kind)
        pos += 12 + size
        if kind == b"IEND":
            break
    if seen[:1] != [b"IHDR"] or seen[-1:] != [b"IEND"] or pos != len(data):
        return "malformed PNG or data after IEND"
    return None


def scan(root, *, pristine=False):
    problems = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            if pristine:
                problems.append(f"{rel}: generated or local file")
            continue
        if path.is_symlink():
            problems.append(f"{rel}: symlink")
            continue
        if any(pattern.search(rel) for pattern in PATTERNS.values()):
            problems.append(f"{rel}: suspicious file name")
        if not path.is_file():
            continue
        if (path.suffix.lower() in BAD_SUFFIXES or path.name.lower() in BAD_SUFFIXES
                or path.name.lower().startswith(".env.")):
            problems.append(f"{rel}: cache, log, key or binary file")
            continue
        if path.suffix.lower() == ".png":
            reason = png_problem(path.read_bytes())
            if reason:
                problems.append(f"{rel}: {reason}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: not UTF-8 text")
            continue
        if "\0" in text:
            problems.append(f"{rel}: binary data")
        for name, pattern in PATTERNS.items():
            for match in pattern.finditer(text):
                if not pristine and rel in ALLOW.get(name, ()) and match.group() in pattern.pattern:
                    continue
                line = text.count("\n", 0, match.start()) + 1
                problems.append(f"{rel}:{line}: {name}")
    return problems


def main():
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
    problems = scan(root)
    for p in problems:
        print(p)
    print(f"hygiene: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
