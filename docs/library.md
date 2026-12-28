# Library format

## Folders and rules

Every visited folder needs a non-empty `CONTEXT.md`. Its body is the folder's
rule set: when a card is selected, the `CONTEXT.md` of every folder from the root
down to the card is added once, before the card. Keep these files short; they are
paid on every selection below them.

`required_for` on a `CONTEXT.md` makes its rules mandatory as soon as one of the
phrases appears in the request, whatever card is selected.

## Cards and sections

Any other `.md` file is a card. The text before the first `## ` heading is the
card header; each `## ` heading starts a section. Fenced code blocks are never
split. A section id is `path/to/card.md#N`.

| Field | Type | Effect |
|---|---|---|
| `description` | string | Shown in catalogues and `/help`; part of the section label |
| `tags` | list | Words people really use for this card; part of the label |
| `weak` | list | Words too common to justify the card alone (they still count with a second clue) |
| `triggers` | list | Phrases: the card is only injected when one appears. A trigger is a gate: one with a content word (3+ letters, not generic) also counts as a clue, a short one such as `q&a` still needs a label word. `/name` entries make a manual-only command |
| `command` | string | `/name` shortcut that loads the whole card, which stays reachable in natural language |
| `required_for` | list | Phrases that select the card before ranking. Set on the header; the whole card is then loaded (all its sections except dated lessons) |
| `intents` | list | Up to 20 one-line implicit phrasings ("the build goes red at random"). Used only for a request that would otherwise select nothing; the whole card is then loaded. See [implicit intents](#implicit-intents) |

The header accepts a strict YAML subset: `key: value` scalars, quoted strings, flow
lists `[a, "b"]` on one line, and block lists (`- item`). Anything else is refused
with its line number.

## How a request is routed

1. A leading `/command` selects its card; `/help` lists commands.
2. The request is split into intents at commas, semicolons, sentence ends and
   conjunctions (`and`, `then`, `but`, `et`, `puis`, `mais`...).
3. Each intent is matched against `required_for` phrases first, then ranked:
   semantic similarity (E5, optional) + label overlap + BM25 + triggers + lessons.
4. A section is kept if it has at least one strong lexical clue (or a validated
   lesson match) and scores within a small window of the best one. An intent
   with no selection can still match an implicit phrasing (`intents`).
5. Selected sections are added with their parent rules, round-robin across intents,
   until the token budget is reached. What does not fit is reported in `hors_budget`;
   intents without a confident match are reported in `incertain`.

The JSON result uses French field names, kept for compatibility with existing
libraries: `selection` (chosen sections), `incertain` (intents without a
confident match), `hors_budget` (sections that did not fit the budget) and
`contexte` (the text sent to the model).

## Implicit intents

A request often describes a symptom rather than naming the card ("our build
turns red randomly" for *Flaky tests*). `intents` lists such phrasings. They
are compared with the request query-to-query, and only for a clause that the
normal ranking left with no selection at all, after negations, homonym rules,
triggers and private prefixes. A clause the normal path already routes never
changes.

* With E5, the best intent must reach a floor (0.90 cosine), beat the closest
  negative anchor (generic chit-chat phrasings, see the profile) by 0.02 and
  the best intent of another card by 0.01.
* Without E5, the clause and the intent must share two informative stems with
  a Dice overlap of at least 0.6, lead the next card by 0.2 and beat every
  anchor.

A selection made this way is marked `"via": "intent"` with the matching
phrase. Write intents the way people describe the problem, not the rule's
words; keep each phrasing on one card (`doctor --routing` reports shared ones).
See the [measurements](../benchmark/implicit/RESULTS.md).

## Compiled metadata (`icm.compiled.json`)

`icm-core enrich` writes suggested `tags`, `weak` words, `intents` and
`eval_cases` per public section into `icm.compiled.json` at the library root.
The file is sorted JSON meant to be reviewed and committed. Each entry carries
the SHA-256 of the section text it was computed from.

* Hand-written front matter always wins: compiled tags, weak words or intents
  only fill a card whose header leaves that field empty. Compiled intents
  select their own section, not the whole card.
* An entry whose section changed is stale: the index ignores it, `check` and
  `doctor --routing` report it, and the next `enrich` recomputes it.
* `--provider heuristic` (default) is local and deterministic.
  `--provider command --command PROG ARGS` runs a program you choose, for
  instance an LLM wrapper: it receives one JSON object per section on stdin
  (`section`, `neighbours`, `limits`) and prints `{"tags", "weak", "intents",
  "eval_cases"}`. Private sections are never sent unless `--private` is given.
  Nothing runs at routing time.
* `icm-core distill ID REQUEST` records a validated routing decision as an
  intent of a section. Distilled intents survive later `enrich` runs.

Run `icm-core index` after `enrich` or `distill`.

## Catalogues

`icm-core index` writes `INDEX.md` in each folder, starting with
`<!-- icm:catalogue-v1 -->`. An `INDEX.md` without that marker is treated as
hand-written and protected: indexing stops instead of overwriting it.
