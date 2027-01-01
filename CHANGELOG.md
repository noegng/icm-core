# Changelog

## 0.3.1 (unreleased)

* Try a trusted Markdown folder with `icm-core --library DIR preview QUERY`.
  This uses a temporary lexical index and offers setup hints without writing
  to the library. A missing library now points CLI users to preview.
* Compare Causes against the 0.3.0 engine in a separate replay check. The original historical check still reports differences.

* Try the router in a local browser with `icm-core ui`. Follow included
  sections back to their Markdown, inspect budget exclusions and copy the
  exact context. The default example needs no configuration. To open a
  trusted library, pass `--library DIR`.

## 0.3.0 (2026-12-31)

* Route, search or read a section from the CLI without a manual indexing
  step. The CLI checks the files on each request and saves changed records
  in a private SQLite cache. These checks scale with library size. Hooks
  and MCP start from an existing cache and refresh in memory.
* Compute a card's relative path once per scan across all its sections.
  In lexical mode, give a specific section heading priority over shared
  labels and reduce unrelated matches on generic verbs in English and
  French questions. Keep essential exceptions with the rule or in its
  parent context.

* Report the line number for missing items in front matter lists such as
  `[a,,b]`. Empty lists, quoted empty strings and trailing commas remain valid.
* Avoid false command conflicts when a card and its parent folder have
  no valid day in common. A single shared day still counts as an overlap.

**Upgrading.** Run `python -m pip install --upgrade icm-core`, make one
CLI request against your library and restart connected clients. If private
prefixes changed, run `icm-core --library DIR --state STATE index --no-catalogs`
with the intended paths before that request. See [automatic updates](docs/library.md#automatic-updates)
for state directory and recovery guidance.

## 0.2.1 (2026-12-31)

* **Privacy fix.** In 0.1.0 and 0.2.0, an MCP section read could expose
  restricted parent text. Upgrade to 0.2.1 and restart connected clients.
  The router also withholds context when it detects an inaccessible
  requirement. Check `blocked` in CLI JSON and MCP results before acting.
  Stop the whole task on a blocked result. Do not retry with private access
  automatically. See [client handling](docs/library.md#client-handling-in-021).
* Commands that also list themselves as supplements keep their place and
  undergo the same access and budget checks as other commands.
* For eligible prompts over 2,000 characters, hooks return a notice instead
  of routing a truncated prompt. The separate 1 MiB limit applies to the
  entire input event. Larger events still receive no injection.
* The Codex installer preserves Unicode paths and validates the configuration
  before writing hooks or TOML. Codex still requires manual hook approval.
* `integrate hermes --yaml mcp` and `integrate hermes --yaml hook` print
  individual configuration fragments for manual review and merging.
* The source distribution now includes the fixtures and scripts needed to
  run the test suite with `python -I scripts/run_tests.py`.

## 0.2.0 (2026-12-29)

* Default lexical routing now recognises direct refusals of quoted public
  card titles in English and French without configured domains. A separate
  request can still select the same card. The default profile setting remains
  `local`. Check `route --explain` for unexpected selections or omissions.
  A qualifier such as “from memory” can be mistaken for a refusal of the
  entire guide. See [negation limits](docs/profile.md#ruling-a-domain-out-negation).

* Opt-in Atlas 3 v3 lexical precision filter (`atlas3 = true` at the top level
  of `icm.toml`, default `false`). In lexical mode only, it drops ordinary
  automatic selections for direct private requests, metalinguistic title
  operations, and explicit scope exclusions using only the full request and
  visible public card titles. Commands, obligations, parent rules, explicit
  `--private`, intents, fallback choices and E5 routing are preserved.
  Rejected cards are not re-injected through `bundle`, `root_on_miss`,
  `fallback` or `hint_on_miss`. **Limits:** deterministic FR/EN heuristics,
  lexical mode only (ignored with E5), card-level titles only (generic
  single-word titles can match broadly, identical public titles only bind the
  first card in path order, and section headings are not excluded separately).
* Opt-in pure-stdlib L2 logistic router (`[fallback] kind = "logistic"` with
  validated JSON `model`, symlinks refused, max 1 MB). Defaults to
  `mode = "fallback"` (uncertain clauses only) and uses the model's
  `prob_threshold` and `margin_ratio` unless `min_score` / `margin` are set
  explicitly in `icm.toml`. Optional `mode = "select"` scores eligible public
  candidates after privacy, negation, manual, ambiguity and trigger filters,
  bypasses automatic `_intent_match`, and keeps distributional statistics
  scoped to admissible public sections. **Limits:** `atlas3 = true` cannot be
  combined with `mode = "select"` (rejected at validation, schema and
  runtime); receipts hash `icm.toml` rather than the external model file.
* Hermes Agent support: `integrate hermes` prints a `mcp_servers.icm-core` YAML
  block, the equivalent `hermes mcp add` command (`--args` last), and an
  optional `hooks.pre_llm_call` entry without writing YAML (even with
  `--write`). Added `icm-core hook hermes` (`extra.user_message` in,
  `{"context": ...}` out, ignoring `conversation_history` and other fields).
  `integrate.status` and `doctor` detect only a direct block-mapping
  `mcp_servers.icm-core` key in `~/.hermes/config.yaml` (limited stdlib YAML
  subset; flow mappings and `hooks.pre_llm_call` are not detected).

* `icm-core doctor` warns when a section can never be returned within the token
  budget, when a card does not fit for its own command or phrase, or when
  `CONTEXT.md` rules use more than half of the budget. `route` now prints
  `Over budget` even when only folder rules could be returned.
* JSON Schema for `icm.toml` (`docs/icm.schema.json`), contributed by @Pybsama.
* Card lifecycle: optional `status`, `valid_from`, `valid_until`, `review_by`,
  `applies_to`, `superseded_by`, `supersedes` and `depends_on`, on a card or a
  folder. Rules not in force are removed before ranking, commands, pins,
  intents, fallback and menu. `--history`, `--as-of` and `--scope` (MCP:
  `include_history`, `as_of`, `scopes`) ask for something else; private cards stay
  out. **A card that already used one of these field names with a valid value is
  now filtered**: check with `doctor --coverage`, or set
  `[lifecycle] selection = "off"`. Cards without them route exactly as before.
* `doctor --coverage` (stale, contradictory, orphaned or unreachable rules),
  `impact PATH` (dependents and unaffected files), `route --explain`, and
  receipts replayed by `replay`. Nothing is logged by default.
* Frozen lifecycle benchmark (`benchmark/lifecycle/`): twin libraries, the same
  filters for Core, E5 and BM25. Contexts without error on 108 requests: 51 without
  a filter, 97 with dates (Core), 67 and 92 (BM25). With a small local model, Core and BM25
  with the same filter give as many right answers.
* Opt-in `negation = "extended"`: more refusals read, fewer descriptions taken for
  one. Opt-in `[intents] menu`: close phrasings listed, never loaded. Both measured on new
  cases (`benchmark/causes/`), failures included. Both options remain off by default.
* Addendum to both benchmarks (`benchmark/addendum/`), after review: corrected scoring and new
  cases. The lifecycle filter still gains (Core 53 to 96 of 108); a tuned BM25 with the same
  filter does as well as Core (96); retries help a small model but not through search; menu
  phrasings are not worth their wrong picks with that model.
  `sensitivity.py` corrects two faults left in the frozen script (a refusal limited to its own
  clause in one BM25 cut, a prompt chosen on a parenthesis): same choice, same conclusions.
* `doctor --coverage` no longer prints a private path that a card writes percent-encoded.
* After review of the unreleased lifecycle work: a private replacement is no longer named when its path is
  written another way (`./`, case, `%70`), nor a private card on the way in `impact`; a receipt
  comes from the same routing and index snapshot as its answer; receipts are read with a size
  limit; two cards may share a `command` when their dates never overlap.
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
