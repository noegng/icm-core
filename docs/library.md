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
   lesson match) and scores within a small window of the best one.
5. Selected sections are added with their parent rules, round-robin across intents,
   until the token budget is reached. What does not fit is reported in `hors_budget`;
   intents without a confident match are reported in `incertain`.

The JSON result uses French field names, kept for compatibility with existing
libraries: `selection` (chosen sections), `incertain` (intents without a
confident match), `hors_budget` (sections that did not fit the budget) and
`contexte` (the text sent to the model).

## Catalogues

`icm-core index` writes `INDEX.md` in each folder, starting with
`<!-- icm:catalogue-v1 -->`. An `INDEX.md` without that marker is treated as
hand-written and protected: indexing stops instead of overwriting it.
