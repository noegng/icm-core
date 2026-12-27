# Changelog

## Unreleased

* README banner (`docs/banner.png`).
* `check_hygiene.py` admits PNG images that hold only pixel data; text, EXIF,
  ICC or timestamp chunks, trailing data and files over 1 MB are refused.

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
