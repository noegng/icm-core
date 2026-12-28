#!/usr/bin/env python3
"""Fail if the tree contains personal paths, e-mail addresses, keys, caches or logs.

Generic checks meant for CI. Usage: check_hygiene.py [ROOT] (default: repository root).
"""

import re
import sys
import zlib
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


# Channels per colour type, and the bit depths the PNG specification allows for it.
PNG_TYPES = {0: (1, {1, 2, 4, 8, 16}), 2: (3, {8, 16}), 3: (1, {1, 2, 4, 8}), 4: (2, {8, 16}), 6: (4, {8, 16})}
PNG_MAX_PIXEL_BYTES = 64 << 20
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def png_pixel_bytes(header):
    """Exact size of the decompressed IDAT stream that IHDR announces, or None if IHDR is invalid."""
    width, height = int.from_bytes(header[:4], "big"), int.from_bytes(header[4:8], "big")
    depth, colour, compression, filtering, interlace = header[8:13]
    channels, depths = PNG_TYPES.get(colour, (0, ()))
    if not width or not height or depth not in depths or compression or filtering or interlace > 1:
        return None
    passes = ADAM7 if interlace else ((0, 0, 1, 1),)
    total = 0
    for x0, y0, dx, dy in passes:
        w, h = -(-max(width - x0, 0) // dx), -(-max(height - y0, 0) // dy)
        if w and h:
            total += h * (1 + -(-w * channels * depth // 8))
    return total


def png_problem(data):
    """Why this PNG is refused, or None if it holds pixels and nothing else.

    Every chunk is checked against the specification, and the IDAT stream must decompress to
    exactly the size IHDR announces, so no byte can hide outside the pixel values. The pixel
    values themselves, and unused entries of an indexed palette (768 bytes at most), are not inspected.
    """
    if len(data) > PNG_MAX_BYTES:
        return f"PNG over {PNG_MAX_BYTES} bytes"
    if not data.startswith(PNG_SIGNATURE):
        return "not a PNG file"
    pos, seen, stream, expected, depth, colour = len(PNG_SIGNATURE), [], [], None, None, None
    while pos + 12 <= len(data):
        size, kind = int.from_bytes(data[pos:pos + 4], "big"), data[pos + 4:pos + 8]
        end = pos + 12 + size
        if end > len(data):
            return "malformed PNG: truncated chunk"
        if kind not in PNG_CHUNKS:
            return f"PNG metadata chunk {kind.decode('latin-1')!r} (strip it)"
        if zlib.crc32(data[pos + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
            return "malformed PNG: bad CRC"
        body = data[pos + 8:end - 4]
        if kind == b"IHDR":
            if seen or size != 13 or (expected := png_pixel_bytes(body)) is None:
                return "malformed PNG: bad IHDR chunk"
            depth, colour = body[8], body[9]
        elif not seen:
            return "malformed PNG: IHDR must come first"
        elif kind == b"PLTE":
            # One palette, before the pixels, only for indexed colour, with at most 2**depth entries.
            if colour != 3 or b"PLTE" in seen or b"IDAT" in seen or not size or size % 3 \
                    or size > 3 * (1 << depth):
                return "malformed PNG: unexpected PLTE chunk"
        elif kind == b"IDAT":
            if b"IDAT" in seen and seen[-1] != b"IDAT":
                return "malformed PNG: IDAT chunks must be consecutive"
            stream.append(body)
        elif kind == b"IEND" and size:
            return "malformed PNG: IEND must be empty"
        seen.append(kind)
        pos = end
        if kind == b"IEND":
            break
    if seen[-1:] != [b"IEND"] or b"IDAT" not in seen or pos != len(data):
        return "malformed PNG or data after IEND"
    if colour == 3 and b"PLTE" not in seen:
        return "malformed PNG: indexed colour without PLTE"
    if expected > PNG_MAX_PIXEL_BYTES:
        return f"PNG over {PNG_MAX_PIXEL_BYTES} bytes once decoded"
    inflate = zlib.decompressobj()
    try:
        pixels = inflate.decompress(b"".join(stream), expected + 1)
    except zlib.error:
        return "malformed PNG: IDAT is not a zlib stream"
    if len(pixels) != expected or not inflate.eof or inflate.unused_data or inflate.unconsumed_tail:
        return "malformed PNG: pixel data does not match IHDR"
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
