![ICM Core: route only the rules a request needs](https://github.com/noegng/icm-core/raw/v0.3.0/docs/banner.png)

# ICM Core

ICM Core gives coding agents the relevant parts of a Markdown rulebook for
each request. Write a rule once, then use it across [supported clients](#clients).

**What is a meta-harness?** A coding agent's harness manages the conversation,
tools and permissions. ICM Core sits alongside it and answers one question
for each turn — *which instructions should the agent see right now?*
The host runs the agent. Routing leaves your Markdown alone. By default,
the CLI keeps a local SQLite index in the library's `.icm/` directory.

[Open the playground](#local-playground) · [Try the CLI](#quickstart) · [Connect a client](https://github.com/noegng/icm-core/blob/v0.3.0/docs/clients.md) · [See the scoring rules](#how-routing-works)

> The default router runs locally without a model service or a request log.
> If a required rule is private, check the [access result](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md#client-handling)
> before acting. See the [changelog](https://github.com/noegng/icm-core/blob/v0.3.0/CHANGELOG.md) for upgrade notes.
> Licensed under [Apache-2.0](https://github.com/noegng/icm-core/blob/v0.3.0/LICENSE). Method credits in [Origins](#origins).

## Try your own Markdown

From this checkout, try a trusted folder without installing anything or connecting a client.

```sh
python3 -I bin/icm-core --library ./notes preview "turbine"
```

Start on a copy. Give each included folder a nonempty `CONTEXT.md` such as
`# Maintenance rules`. Put the following in `guide.md` and repeat the command.

```markdown
# Manual

## Turbine
Inspect the rotor.
```

Look for “Inspect the rotor.” in the actual context. README.md is skipped.
A `###` heading stays in the body and does not start a searchable section.
Preview uses a temporary lexical index, honors access and budget limits, and
requires fallback to be disabled. It writes no library files. On a miss,
structural hints are suppressed for libraries with private prefixes.
Review the result before explicitly connecting any client.

## Local playground

See exactly which instructions an agent would receive before connecting one.
From this checkout, run the following command using Python 3.11+ with SQLite FTS5.
The playground requires 0.3.1 or later. Documentation links below refer to the published 0.3.0 baseline.

```sh
python3 -I bin/icm-core ui
```

On Windows, use `py -3 -I bin/icm-core ui`. After installing this checkout
with `python -m pip install .`, use `icm-core ui`.

The browser opens with a real result from the bundled example library.
Select **Pagination** and follow a file to its instructions. Try a budget
of 50 tokens, run again, then restore the budget. **Markdown** shows the
exact text that **Copy** puts on the clipboard. The example rules stay
in English when you switch the interface to French.

The server listens only on `127.0.0.1` and prints its URL. Use `--no-open`
to open the link yourself or `--port 8080` to choose a port. Stop it with
Ctrl+C in the terminal. It needs no web build, model, account or API key.

To try a trusted folder, run `icm-core ui --library ./my-library` and keep
the full session link private. The UI never picks a library from your
current directory, environment or CLI config. It reads Markdown on each
request and uses a separate temporary index, removed on normal shutdown.
Private prefixes stay excluded. The playground uses lexical routing and
requires a library without a second-stage fallback. For other backends or
profiles use the CLI below.

## Quickstart

Use Python 3.11 or newer with SQLite FTS5. In a new folder, create a
virtual environment and try one request.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install icm-core
icm-core init my-library
icm-core --library my-library --state my-library/.icm route "review this pull request"
```

On Windows use `py -3` and activate with `.venv\Scripts\Activate.ps1`.
The two paths above keep this example separate from any configured library
and cache. To install from a checkout, run `python -m pip install .` at
the repository root instead. You can also pass a local wheel path to pip.

### Read the result

Look for the parent rule “Keep answers short” followed by the checklist
“Read the linked issue first”. Open `my-library/review.md`, change the
checklist and repeat the last command. You should see your edit immediately.
There is no need to choose a model, add tags or run a background service.

The starter consists of two ordinary Markdown files and a Git ignore rule
for the cache. To use your own folder, skip `init`. Point the two paths at
that library and its own private state directory.

- Put shared instructions in a non-empty `CONTEXT.md` in every folder.
- Use descriptive titles and `##` headings for individual rules in other
  Markdown files. Choose words people actually use in their questions.
- A match includes whole sections and their parent rules once. If they
  cannot fit together, check the budget warning. An unrelated question
  normally produces no context.

## The workflow

On the first request the CLI creates a local SQLite cache. Later requests
check the Markdown and update changed sections. Nothing writes catalogues
unless you ask for `index`. Keep the library and state private. A cache
includes even rules that your client may not read.

After the first CLI request, [connect a client](https://github.com/noegng/icm-core/blob/v0.3.0/docs/clients.md). A hook
can supply context before the model sees the question. If it already did,
reuse it. Otherwise call `icm_route`. For details use `icm_search` and
`icm_read_section`. These clients refresh in memory and leave files alone.
For a change to access rules, review the profile, run `index --no-catalogs`
with the same paths and restart persistent clients before resuming.

For an unexpected selection, try `route --explain`. For unavailable rules,
pause and check [cache recovery](#cache-recovery).
`doctor` is optional and read-only. Use `--help` for the full command list.

### Cache recovery

Retry if a request overlaps an edit. If the library is invalid, check your
Markdown and access settings locally. For a damaged cache, choose a new,
private state directory and run `icm-core --library DIR --state STATE index
--no-catalogs`. Use the same paths in your clients. A temporary in-memory
index can answer a CLI request on a read-only disk, but clients still need
an initial persistent index. See `docs/library.md` in this checkout for
details of automatic updates.

## Why

A small context leaves more room for the request. The
[benchmark](https://github.com/noegng/icm-core/blob/v0.3.0/benchmark/README.md) compares no instructions, all instructions
and routing on held-out synthetic requests. The [follow-up](https://github.com/noegng/icm-core/blob/v0.3.0/benchmark/followup/RESULTS.md)
also measures the risks of adding a root rule on a miss, weakening verbs
globally or matching arbitrary text in the body. These are historical
measurements. Read the limitations before quoting a number.

For a larger fictional library, use `icm-core init demo --example` in a
separate folder. With lexical routing, “How should I handle pagination?”
selects Pagination with its parents. Asking for both pagination and
versioning brings both sections.

## Old rules stay out of the way

Mark a replaced or refused rule, or move it to a folder whose `CONTEXT.md` says
`status: archived`. It is no longer served, and the result names its replacement.

```yaml
status: superseded          # active, superseded, rejected or archived
valid_until: 2025-06-30
superseded_by: development/api.md
```

```sh
icm-core route "How do I paginate?"                      # the rule in force
icm-core route --history "How did we paginate before?"   # old rules too, marked HISTORY
icm-core route --as-of 2025-06-01 "How do I paginate?"   # the rules of that day
icm-core route --explain "How do I paginate?"            # why each card was kept or dropped
icm-core doctor --coverage                               # expired, orphaned or contradictory rules
```

Cards without these fields behave as before. Private cards stay out, history or
not. Details: [lifecycle](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md#lifecycle).

## Library format

A library is a folder tree. Every folder has a `CONTEXT.md` with the rules that
apply to everything below it. Every other Markdown file is a card, split into
sections at level-two headings.

```markdown
---
description: "Design and evolve HTTP APIs without breaking clients."
tags: [api, endpoint, versioning, pagination]
status: active            # optional lifecycle: superseded, rejected, archived
weak: [http]              # too common to justify the card alone
triggers: [openapi]       # optional: only inject when one of these phrases appears
required_for: ["breaking change"]   # optional: always inject for these phrases
command: /api             # optional: `/api` loads the whole card
---
# HTTP APIs

## Pagination

Use cursor pagination for lists that can grow.
```

Names starting with `.` or `_`, symlinks, `README.md`, `AGENTS.md` and `INDEX.md`
are never cards. `icm-core index` writes an `INDEX.md` catalogue in each folder.
Sections whose heading ends with a date, such as `## Lesson: pin the clock (2026-03-14)`,
are treated as validated lessons when the E5 encoder is enabled.

Details: [docs/library.md](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md).

## How routing works

The default path is deterministic. It uses SQLite FTS5 and can also use
a local E5 encoder. The [profile](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md) controls optional stages,
including a fallback that can invoke an external command on a miss.

**When the cache updates**, each section of each card becomes one
record: `path/card.md#N`. The record keeps:

* the section text;
* its parent `CONTEXT.md` chain;
* a *label*, made of the card title, the section heading, the description and
  the tags.

Labels and bodies go into an FTS5 table. With `--backend e5`, each section
also gets an embedding of `passage: label + body`.

**At request time** (`route`, the hook, or MCP `icm_route`):

0. **Only the rules in force are loaded.** Retired and expired cards are removed
   before anything is scored ([lifecycle](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md#lifecycle)).
1. **Commands first.** `/help` lists the modes. A known `/name` loads its whole
   card. Short continuations such as "ok" or "continue" return nothing.
2. **Negations are removed.** A `negation_domains` entry in `icm.toml`, such
   as "not an incident" for `operations/`, removes that branch from the
   clause.
3. **The request is split into intents** at commas, semicolons, sentence ends
   and conjunctions ("and", "then", "but", "et", "puis", "mais"...). Each
   intent is routed separately, so a mixed request can get two cards. An
   intent with no match is reported instead of dragging in a weak card.
4. **Mandatory rules come before ranking.** A `required_for` phrase on a card
   or on a `CONTEXT.md` selects it directly.
5. **Every other section is scored**:

   | Signal | Contribution |
   |---|---|
   | Base | E5 cosine similarity, or a flat 0.80 in lexical mode |
   | Strong label words shared with the intent | +0.04 each, at most +0.09 |
   | Generic label words from a built-in list ("check", "summary"...) | +0.01 each, at most +0.015 |
   | BM25 over label (weight 4) and body (weight 1), relative to the best match | at most +0.05 |
   | A matching `triggers` phrase | +0.045 |
   | A dated lesson close to the request (E5 only) | at most +0.13 |

6. **Selection is conservative.** A section is kept only if all three hold:
   * it has a *strong clue*: a non-weak label word or trigger, or a lesson match
     of at least 0.935;
   * it scores at least 0.81;
   * it is within 0.028 of the best score.

   In lexical mode, the flat 0.80 base means nothing passes without real
   lexical evidence. Cards with `triggers` stay silent unless a trigger
   appears. A section whose only clue is a word from its card's `weak` list is
   dropped. Private prefixes are removed *before* the best score is computed,
   so a private card can never push a public one out.

   The default lexical router uses two more clues to narrow a match:

   * In questions such as “How do I handle …?” or “Comment gérer … ?”,
     a general verb introducing a description is weak on its own when the
     object matches a section heading or is a pronoun such as “this”.
     This applies to handle, address, tackle, manage, gérer, aborder and traiter
     in these question forms. An explicit tag, title, heading, trigger or
     repetition in the section text preserves the clue.
   * If sections of one file share exactly the same strong clues, a match
     specific to a heading takes precedence over shared labels. A sibling
     with matching words in its text stays eligible. A related exception
     without any matching words can be missed. Put essential limits in the
     same section or in the parent rules. Commands, triggers and mandatory
     rules keep their bundles. Raw search still shows the ranked candidates.

   With E5 there is one exception. A section with no lexical clue is still
   served when its cosine similarity is at least 0.885 and at least 0.015
   ahead of any other card. The intent is then also flagged as uncertain. With
   `root_on_miss = true`, a lexical miss returns the root `CONTEXT.md` only
   ([details](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md#root-guidance-on-a-miss)).
7. **The context is assembled within the budget.** Intents take turns, one
   selected section at a time. Each section brings its parent `CONTEXT.md`
   rules, added only once. A section that does not fit is listed in
   `hors_budget` and never truncated.

Example with the fictional library and the lexical backend:

```console
$ icm-core --library demo route --json "How should I paginate this list endpoint, and what is the capital of France?"
```

```json
{
  "selection": [
    {"id": "development/api.md#1", "score": 0.89, "indices": ["endpoint"]},
    {"id": "development/api.md#0", "score": 0.8888, "indices": ["endpoint"]}
  ],
  "incertain": ["what is the capital of France?"],
  "hors_budget": [],
  "tokens": 158,
  "contexte": "### CONTEXT.md\n# Example library\n...\n### development/api.md · HTTP APIs\n## Pagination\n..."
}
```

The first intent matches the API card. Its score is 0.80 base, +0.04 for the
label word "endpoint" and +0.05 for the best BM25 match. The second intent
matches nothing and is reported in `incertain` (uncertain). The model receives
158 tokens instead of the whole library.

Field names are French, kept for compatibility: `indices` are the matched
clues, `incertain` the intents without a confident match, `hors_budget` the
sections that did not fit, and `contexte` the text sent to the model.

`icm-core search "..."` shows the ranking before selection. `icm-core eval
cases.json` scores routing against your own expected sections. Field reference
and catalogues: [docs/library.md](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md). Library-specific rules:
[docs/profile.md](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md).

### Lexical precision filter (opt-in: `atlas3`)

In lexical mode, you can enable the Atlas 3 v3 precision filter at the top
level of `icm.toml`:

```toml
atlas3 = true
```

It is a strict boolean and defaults to `false`. When enabled, it runs in
lexical mode only, right after candidate ranking and before fallback,
supplements, context assembly and budgeting, preserving candidate order and
scores.

It inspects only the full request and visible public card titles (never private
prefixes, section bodies or hidden commands) to drop ordinary automatic
selections when a clause is:

* a direct request for a private or confidential record (policy questions about
  protecting records stay active; mixed queries keep active public clauses);
* a metalinguistic operation on a literal title or quoted string (for example
  counting letters, while legitimate content requests with quotes stay active);
* an explicit scope exclusion, while preserving double-negation retention,
  inclusive markers (`not only` / `pas seulement`) and existential problem
  statements; explicit revision markers (`actually` / `finalement`) let the
  last override win.

Commands, `required_for` and scoped obligations, parent `CONTEXT.md` rules,
confidentiality filters, semantic (E5) routing, explicit `--private` access,
intent matches and fallback choices are preserved. A rejection never triggers a
new fallback, never re-injects the rejected section through card bundling,
`fallback`, or `root_on_miss`, and never lists it in `hint_on_miss` (including
weak-intent suggestions).

`atlas3 = true` cannot be combined with `[fallback] kind = "logistic"` and
`mode = "select"` (rejected explicitly at validation and runtime). Default
`mode = "fallback"` remains compatible.

**Limits:** deterministic FR/EN heuristics only; lexical mode only (ignored
with E5); card-level titles only, so generic single-word titles can match
broadly and individual section headings are not excluded separately. It does
not replace semantic understanding or private prefix isolation.

### Requests that name no card (opt-in)

Some requests describe a symptom ("the deck is slippery this morning") without
any label word. Four mechanisms can help. All are off by default and apply only
to an intent that selected nothing, so they never replace a confident match:

* **`intents`**: phrasings written on a card, matched with E5 or by stem overlap
  in lexical mode, behind a cosine floor and negative anchors
  ([details](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md#implicit-intents)).
* **`icm-core enrich`** compiles tags, weak words and intents into a versioned
  `icm.compiled.json`, either from a local heuristic or an external command you
  choose; front matter wins. `icm-core distill ID "request"` records a
  validated routing as an intent
  ([details](https://github.com/noegng/icm-core/blob/v0.3.0/docs/library.md#compiled-metadata-icmcompiledjson)).
* **`hint_on_miss`** lists a few candidate cards (descriptions only, within the
  budget) without loading them.
* **`[fallback]`** asks a local cross-encoder or your own classifier to choose
  among public candidates or none
  ([details](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md#uncertain-clauses-menu-and-second-stage)).

`icm-core doctor --routing` lists unreachable cards, label collisions and
transverse words worth marking weak ([`auto_weak`](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md#transverse-words-auto_weak)).
On a frozen benchmark of 92 held-out requests, no mechanism met the decision
rule: intents found 2 of 32 implicit requests with no loss, and the menu listed
the right card for 23 of the 32 misses
([results](https://github.com/noegng/icm-core/blob/v0.3.0/benchmark/implicit/RESULTS.md)).
A [later benchmark](https://github.com/noegng/icm-core/blob/v0.3.0/benchmark/causes/RESULTS.md) looked for the cause: the best phrasing is often the
right one, but no score separates it safely from a wrong one. With `[intents] menu`,
such a card is listed, not loaded: 31 of 40 with E5, against 17, and 23 against 9 on
[new cases](https://github.com/noegng/icm-core/blob/v0.3.0/benchmark/addendum/RESULTS.md). There, a small model choosing from the list
made as many new mistakes as new right picks: try it with your own agent first.

A request can also rule a folder out: "ignore the incident rules". By default only a
negation next to the word is read; [`negation = "extended"`](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md#ruling-a-domain-out-negation)
reads more forms, and stops taking "there is no incident owner" for a refusal.

## Private content stays outside

ICM Core ships no personal content. Point it at your library:

* `--library DIR`, or `ICM_LIBRARY`, or `library = "..."` in
  `~/.config/icm-core/config.toml`;
* list private prefixes in the library's `icm.toml` (for example
  `private = ["personal/"]`). Hooks and default routing never inject them; MCP and
  the CLI include them only on explicit request (`include_private`, `--private`).

Library-specific routing rules (homonyms, negated domains, extra pins) also live in
`icm.toml`, not in the engine: [docs/profile.md](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md).

Keep the library and its SQLite state out of the source tree. The index
contains the full text of private cards. Anyone with file access can read
them, and a connected MCP client can explicitly request them. Use a separate
public-only library for untrusted clients. Generated catalogues also contain
titles and descriptions. Never put sensitive text in a public parent rule.

Give each library its own state directory (default `.icm/` in that library).
Unbound legacy indexes need one explicit `icm-core --library DIR index`. On a private
prefix change, check the profile, reindex and restart long-lived clients.
After moving a library choose a fresh `--state` directory. See the
[state and privacy guide](https://github.com/noegng/icm-core/blob/v0.3.0/docs/profile.md#state-and-privacy).

## Clients

| Client | Pre-routing hook | MCP server |
|---|---|---|
| Claude Code | `UserPromptSubmit` | yes |
| Codex | `UserPromptSubmit` (trust it with `/hooks`) | yes |
| Antigravity CLI | `PreInvocation` | not covered yet |
| T3 Code | through its Codex or Claude provider | yes (environment setting) |
| Hermes Agent | `pre_llm_call` (optional) | yes (print-only config) |

```bash
icm-core --library my-library integrate hermes --yaml mcp                  # print the MCP block only
icm-core --library my-library integrate claude-code                         # print what would change
icm-core --library my-library integrate claude-code --home "$HOME" --write  # write it
```

`--write` always needs an explicit `--home`, backs up the file once and never adds
an entry twice. The hook skips short acknowledgements, native slash
commands and inputs over 1 MiB. Check notices before acting. Prefix a message with `ICM` to force routing,
for example `ICM /help`. Details: [docs/clients.md](https://github.com/noegng/icm-core/blob/v0.3.0/docs/clients.md).

## Semantic routing (optional)

```bash
pip install 'icm-core[e5,tokens]'
icm-core setup-model      # downloads the pinned multilingual E5 small model and o200k vocabulary
icm-core --library my-library index --backend e5
```

`setup-model` downloads the optional model files, pinned by SHA-256.
The playground only serves the local browser on the loopback interface.
Without the extras, routing is lexical (labels, tags, BM25 over SQLite FTS5) and
token counts are conservative estimates.

## Origins

The library format follows the **Interpretable Context Methodology** (ICM) by
Jake Van Clief and David McDermott:
[Interpretable Context Methodology: Folder Structure as Agentic Architecture](https://arxiv.org/abs/2603.16021).
ICM uses folders as the agent's architecture. Each folder has a `CONTEXT.md`
contract, catalogues are generated, and a step loads only what it needs.

The method is packaged as the agent skill
[icm-architect](https://github.com/RinDig/icm-architect) (MIT). icm-architect
works at **design time**. It turns a process or an existing folder into an ICM
workspace, checks links and builds indexes. An agent then reads the right files
itself.

ICM Core works at **run time**, on a library of rules and guidelines rather
than a staged pipeline. It adds:

* **Per-request routing.** Before each prompt reaches the model, ICM Core
  selects the relevant sections and adds the parent `CONTEXT.md` rules. The
  result stays under a token budget. When nothing matches, it says so instead
  of guessing.
* **Card labels in front matter:** `tags`, `weak`, `triggers`, `required_for`
  and `command`. Library-specific rules, such as homonyms, negated domains and
  pins, live in `icm.toml`. None of them are in the engine.
* **Delivery to clients**, through pre-routing hooks and a read-only MCP
  server, with `integrate` snippets for Claude Code, Codex, Antigravity CLI,
  T3 Code and Hermes Agent.
* **Private prefixes.** They are never injected by hooks or default routing,
  and are returned only on an explicit request.
* **Lexical ranking with optional E5 ranking.** Lexical ranking uses labels
  and BM25 over SQLite FTS5. The optional multilingual E5 encoder is pinned by
  SHA-256. Routing makes no network calls.
* **Maintenance tools:** `doctor` (index freshness, token budget, profile, clients) and
  `eval`.
* **A reproducible benchmark** that compares no instructions, all instructions
  and routing, with frozen protocols and raw results.

ICM Core contains no code from icm-architect. The two tools can be used
together: build or restructure a library with icm-architect, then serve it with
ICM Core. ICM Core is not affiliated with or endorsed by the authors of ICM or
icm-architect.

## License

Apache License 2.0. See [LICENSE](https://github.com/noegng/icm-core/blob/v0.3.0/LICENSE) and [NOTICE](https://github.com/noegng/icm-core/blob/v0.3.0/NOTICE).

## Development

```bash
python3 -I scripts/run_tests.py           # full suite, standard library only
python3 -I benchmark/followup/study.py verify
python3 -I benchmark/causes/study.py verify     # needs the e5 extra and its model
python3 -I benchmark/lifecycle/study.py verify   # needs the e5 extra and its model
python3 -I benchmark/addendum/study.py verify    # partial without the e5 extra
python3 -I benchmark/addendum/sensitivity.py verify
python3 -I scripts/check_install.py       # after pip install . in a fresh venv
python3 scripts/check_clients.py          # real Codex and Claude Code, throwaway profiles
python3 scripts/check_hook_clients.py claude
python3 scripts/check_hygiene.py          # paths, e-mails, keys and caches
```

See [CONTRIBUTING.md](https://github.com/noegng/icm-core/blob/v0.3.0/CONTRIBUTING.md).
