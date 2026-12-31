# Library format

## Folders and rules

Every visited folder needs a non-empty `CONTEXT.md`. Its body is the folder's
rule set: when a card is selected, the `CONTEXT.md` of every folder from the root
down to the card is added once, before the card. Keep these files short; they are
paid on every selection below them.

`required_for` on a `CONTEXT.md` makes its rules mandatory as soon as one of the
phrases appears in the request, whatever card is selected.

## Automatic updates

The first CLI request builds an index for the selected folder. Use a
dedicated library with a trusted profile. Its files, compiled metadata
and cache can contain private text. Keep them out of source control.
No tags or front matter are required.

Before routing, search or a section read, Core compares the indexed content
with the current files, including inherited rules, compiled metadata and
section IDs. It checks again before returning the result. Preserving a
file’s timestamp and length does not bypass the check. Reads scale with
library size. Only changed records are rewritten, including the children
of a changed parent. Renaming a file changes its section IDs.

- The CLI maintains SQLite in the state directory. Use a separate writable
  `--state` for a read-only library. If storage is read-only, a request
  may work from a temporary in-memory copy. Nothing is persisted there.
- MCP and hooks need an initial cache. Run the first CLI request before
  attaching a client. They apply changes in memory on every request.
  Running the CLI again saves the updates for future requests.
- If a request races with an edit, retry on a stable folder. Core cannot
  lock your editor or revoke text already sent to a client. To replace a
  set of files or change permissions, pause clients during the change.
- A profile change requires checking the settings and restarting long-lived
  clients. After changing private prefixes, explicitly run
  `icm-core --library DIR --state STATE index --no-catalogs` first.
  Never relax access or delete the profile to fix an error.
- If the cache is locked, retry. For invalid Markdown, fix the source.
  For a damaged or foreign cache, use a fresh, private state folder and
  run the same index command with the new path. Keep that path in every
  client. Do not copy a cache between libraries.
- A missing or invalid rule set can produce an error or a generic hook
  notice. Pause on an error, a blocked result or a required rule that
  did not fit. Do not infer permission from a silent hook.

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
| `status` | string | `active`, `superseded`, `rejected` or `archived`. See [lifecycle](#lifecycle) |
| `valid_from`, `valid_until` | date | First and last day the rule applies, `YYYY-MM-DD` |
| `review_by` | date | After this day the rule is still served, with a note to verify it |
| `applies_to` | list | Names of the projects or teams concerned (`--scope`) |
| `superseded_by`, `supersedes`, `depends_on` | path, lists | Other files, as paths from the library root |
| `intents` | list | Up to 20 one-line implicit phrasings ("the build goes red at random"). Used only for a request that would otherwise select nothing; the whole card is then loaded. See [implicit intents](#implicit-intents) |

The header accepts a strict YAML subset: `key: value` scalars, quoted strings, flow
lists `[a, "b"]` on one line, and block lists (`- item`). Anything else is refused
with its line number.

## Lifecycle

A library keeps its past: replaced rules, refused proposals, old quotas. Without
a mark, an old copy looks exactly like the rule in force. Mark it in the header:

```yaml
status: superseded
valid_from: 2024-01-01
valid_until: 2025-06-30
superseded_by: development/api.md
```

**A card without these fields changes nothing.** It stays eligible, as before.
Unknown values, such as `status: draft` written for another tool, are ignored,
never hide the card and are reported by `check` and `doctor --coverage`.

| The card is | By default | With `--history` |
|---|---|---|
| `active`, or has no status | served | served |
| `superseded`, `rejected`, `archived` | left out | served, heading marked `HISTORY, not in force` |
| outside `valid_from` … `valid_until` | left out | served, marked |
| past `review_by` | served, marked `review due` | same |
| private | left out | **left out** (only `--private` includes it) |

* **Left out means absent.** The router is built from the admitted cards only,
  word statistics included. An old card cannot win a ranking, hold a command,
  reach the fallback stage or appear in the menu.
* **Left out is not hidden.** The result lists the public cards that would have
  answered under `withheld`, with the reason and the replacement.
* **A past date.** `--as-of 2025-06-30` serves the rules in force that day. A
  superseded card counts only if it has a `valid_until`; a rejected one never does.
  Give the new card a `valid_from`, or both come back.
* **Scope.** `--scope billing` leaves out the cards declared for other scopes.
  Without it they are served with `applies only to …` in their heading.
* **A retired folder.** The same fields work in a `CONTEXT.md` and apply to
  everything below. Put `status: archived` in `archive/CONTEXT.md`, then retire a
  card by moving it there. The more restrictive of folder and card applies.
* A new card can take over the `command` of a retired one. Two cards that are not
  retired may share a command only if their dates never overlap: the one in force
  on the requested date answers. Anything else stops `index` with an error.
* Declared paths start at the library root. `./` and `//` are cleaned up; `..`,
  a leading `/`, a backslash or a URL makes the field invalid (`check` names it).
  A replacement under a private prefix is never named, whatever its spelling.

The MCP tools take `include_history`, `as_of` and `scopes`. `icm_read_section`
reads any public id and says whether the rule is `current`. Hooks only inject
rules in force. To weaken the filter for a whole library, see
[`[lifecycle]`](profile.md#lifecycle-selection). Changes apply on the next request. The [measurements](../benchmark/lifecycle/RESULTS.md) show what
each step brings.

## Keep shared rules short

A card is always returned with the `CONTEXT.md` rules of its folders, and those
rules count in the budget. `icm-core doctor` warns when:

* a section can never fit with them;
* a card is left out for lack of room when asked by its own command, trigger or
  required phrase;
* they use more than half of the budget.

Other requests that need several cards can still run out of room: `route` then
reports `Over budget`.

## Check a library (`doctor --coverage`)

`icm-core doctor --coverage` reads the files and reports, with paths and line
numbers: active cards past their end date, retired cards without a live
replacement, one-sided or looping replacements, references and links to missing
files, current rules that rely on retired ones, cards that look retired but are
still served, twins with the same title, overdue reviews, rule lines naming a past
end date, and mandatory rules, commands or phrases no card in force can deliver
any more. It exits with 1 on a broken declared reference. Private cards are counted,
not named, unless you pass `--private`. `--as-of DATE` makes a run repeatable.

It cannot find an old copy that nothing distinguishes from the current rule.
It only points at shared titles, telltale folder names and past dates.

`icm-core impact PATH` lists the files that depend on a card or a `CONTEXT.md`
(parent rules, `depends_on`, replacements, links, `icm.toml`), what must be
rebuilt, and how many files were checked and are not affected.

## Explain and replay a decision

`route --explain` says, for each part of the request, which candidates were
considered and why each was kept or dropped. Private cards are never listed.

Nothing is logged. To keep a decision, ask for a receipt:

```sh
icm-core route "How do I paginate?" --receipt decision.json
icm-core replay decision.json "How do I paginate?"   # 0: same decision, 1: it changed
```

The receipt holds the date, the options, digests of the engine, index and
profile, the public section ids and a digest of the context. It leaves out the
request (`--with-request` stores it) and counts private sections without naming
them. Section ids and scope names are still readable: treat a receipt like the
library it comes from. It shows what was selected, not that an agent followed it.
The answer and its receipt come from one routing on one snapshot of the index.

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
A phrasing that is close but not enough to load can still be listed, with
[`[intents] menu`](profile.md#uncertain-clauses-menu-and-second-stage).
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

The next request picks up valid compiled metadata after `enrich` or `distill`.

## Catalogues

Normal requests leave catalogues alone. The optional `icm-core index` writes `INDEX.md` in each folder, starting with
`<!-- icm:catalogue-v1 -->`. An `INDEX.md` without that marker is treated as
hand-written and protected: indexing stops instead of overwriting it.

### When a required dependency is unavailable

A private prefix controls access. It does not cancel an active obligation.
For example, if a public request activates rules in a restricted folder,
the router returns no context for the entire request, including other intents.
The JSON result has `blocked: true`, one generic notice in `incertain`, zero
tokens and no selections, traces or paths. The hook passes on only that
notice. The client must pause before acting. A hook cannot enforce that pause.

This applies to matches in the current routing view, including mandatory
cards, active pins and supplements, parent rules and inseparable sections.
It does not activate rules for an unrelated request, a declined topic removed
by the parser, a card outside the current view, or a hypothetical addition.
Normal budget reporting still applies to visible obligations. Explicit
private access is a separate choice. A direct MCP section read that requests
an unavailable parent returns a generic error. A public section can still be
read without its parents by setting `include_parents` to false.

Receipts record only the extra flag `blocked: true` for this outcome, so
replay can distinguish it from a miss. If public mandatory folder rules
alone exceed the budget, routing can stop before ranking any cards. That
outcome retains the existing public budget warning and returns no context.

Access checks cover every recognized obligation, even when the same card
also ranks independently. They preserve the existing public ranking and
budget decisions. If allocation stops at a budget warning, a later optional
card that is never reached cannot replace that warning with an access block.

<a id="client-handling-in-021"></a>

#### Client handling

Use `icm-core route --json` or MCP `icm_route`. A successful CLI exit or a
successful MCP tool call only means the request ran. Check `blocked` before
using any context. If true, stop the whole task, including public parts.
Do not retry with private access automatically. If the field is absent,
still check budget warnings, uncertainty and errors. Hook clients should
also treat the generic hook notice as a stop signal.

MCP accepts queries up to 2,000 characters. For a longer eligible prompt,
the hook skips routing and sends only a notice to use the CLI on the full
request. Check the [hook limits](clients.md#what-the-hook-sends). Never
treat hook silence or search results as clearance.
