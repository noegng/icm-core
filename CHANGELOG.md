# Changelog

## Unreleased

* Opt-in help for intents that select nothing; defaults are unchanged:
  `intents` in front matter (E5 or stem overlap, cosine floor, negative
  anchors), `auto_weak` from local label frequency, `hint_on_miss` candidate
  menu, and a `[fallback]` second stage (local ONNX cross-encoder or external
  classifier limited to public, non-negated candidates or none).
* `icm-core enrich` writes a versioned `icm.compiled.json` keyed by content
  digest (local heuristic or external command); `icm-core distill` records a
  validated routing; `index`, `check` and `doctor` report stale entries.
* `icm-core doctor --routing`: unreachable cards, lexical and semantic
  collisions, shared intents, `auto_weak` candidates.
* Frozen implicit-request benchmark (`benchmark/implicit/`): 92 held-out
  requests, 11 arms; no arm met the decision rule.
* README banner (`docs/banner.png`).
* `check_hygiene.py` admits PNG images that hold only pixel data; text, EXIF,
  ICC or timestamp chunks, trailing data and files over 1 MB are refused.
* `check_hygiene.py` also checks PNG structure: chunk CRCs and order, a valid
  IHDR, one palette for indexed colour only, consecutive IDAT chunks whose zlib
  stream decodes to exactly the size IHDR announces, and an empty IEND, so no
  bytes can hide outside the pixel values.

## 0.1.0 (2026-12-27)

* `integrate codex --write` checks the TOML before writing and leaves an
  incompatible `config.toml` untouched; `--state` is passed to hooks and MCP.
* Windows: hook commands use cmd.exe quoting; hooks and MCP talk UTF-8 on any
  code page.
* Clear errors for a damaged index or a SQLite build without FTS5; JSON-RPC
  `-32602` for non-object `params`; empty front matter accepted.
* Apache-2.0 license, NOTICE and credits for the Interpretable Context
  Methodology and icm-architect.
* Optional lexical root fallback, evaluated on two additional handbooks.
* Library-bound state and private-prefix checks. Reindex legacy state once.
* Offline install checks and matched routing replay from the exported tree.

* First local release, split from a private library: routing engine, library
  profile (`icm.toml`), CLI, `doctor`, hooks for Claude Code, Codex and
  Antigravity CLI, a standard-library MCP server, client integration snippets,
  a fictional example library and a reproducible benchmark.
