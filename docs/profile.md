# Library profile (`icm.toml`)

Library-specific behaviour lives next to the library, never in the engine. Every
top-level key is optional and unknown keys are refused.

For completion and validation, associate `icm.toml` with the
[JSON Schema](icm.schema.json) in your TOML editor. A local copy works offline.
For example, the schema catches a misspelled `hint_count` or a fallback of kind
`command` without a command to run. Core still checks the loaded TOML, including
Python regular expressions and finite numbers.

With Taplo installed, you can check the bundled profile from the repository root.

```sh
taplo check --schema "file://$PWD/docs/icm.schema.json" src/icm_core/example_library/icm.toml
```

## Example profile

```toml
version = 1
budget = 2000                     # default token budget
root_on_miss = false              # optional public root on lexical misses
hint_on_miss = false              # list (never load) candidate cards for uncertain clauses
hint_count = 3                    # 1 to 5 candidates in that menu
negation = "local"                # or "extended": read more ways to rule a domain out
compiled = "icm.compiled.json"    # metadata written by icm-core enrich
private = ["personal/", "todo/"]  # never injected by hooks or default routing
continuations = ["ok", "continue"]  # short replies that mean "resume", no routing

[status]                          # rewrite "where are we?" into a richer query
phrases = ["where are we"]
query = "status progress next task"

[messages]                        # translate user-facing notes
private_note = "Card reserved for explicit requests."
rules_label = "Rules"             # link label in INDEX.md catalogues

[hook]
marker = "[ICM · pre-routed]"     # first line of the injected context
skip_prefixes = ["/", "<"]        # prompts left alone unless prefixed with ICM
ack = '(?:ok|thanks|yes|no)[.!? ]*'

[[negation_domains]]              # "not an incident" removes operations/ from this clause
prefix = "operations/"
terms = ["incidents?", "outages?"]

[[ambiguous]]                     # homonyms: ignore a card when a pattern is present
prefix = "music/pitch.md"
pattern = '\b(?:startup|investor)\b'

[[command_namespaces]]            # accept /plugin:name for commands under a folder
prefix = "/my-plugin:"
restrict_to = "methods/"

[[scoped_pins]]                   # while a scope is active, pin a card on a phrase
scope = "events/"
pin = "events/submission/readme.md#0"
pattern = ' readme '

[[supplements]]                   # always add a card for some commands or its triggers
id = "tools/browser.md#0"
commands = ["/extract"]

[intents]                         # implicit phrasings (see docs/library.md)
menu = false                      # with hint_on_miss, also list cards with a close phrasing
default_anchors = true            # generic chit-chat prototypes an intent must beat
negative_anchors = ["order lunch for the team"]   # added to the defaults

[auto_weak]                       # demote label words spread over many folders
enabled = false
share = 0.5                       # share of the library's folders
min_folders = 3

[lifecycle]
selection = "dated"               # dated, archive or off

[fallback]                        # optional second stage, uncertain clauses only
kind = "none"                     # none, command or cross-encoder
command = []                      # kind = "command": program and arguments
model_dir = ""                    # kind = "cross-encoder": model.onnx + tokenizer.json
top_k = 5
timeout = 2.0
min_score = 0.5                   # cross-encoder only
margin = 0.1                      # cross-encoder only

[[cwd_hints]]                     # hooks: add a word when the client runs in a folder
path = "../events"                # relative to the library
append = " event"
unless = '\bevents?\b'
```

`scoped_pins` with a `weak_pattern` keeps the normal ranking when only the weak
pattern matches and nothing else was pinned. Patterns are Python regular expressions
applied to the normalised clause (lowercase, no accents, single spaces, padded with
one space at each end).

## Root guidance on a miss

Put `root_on_miss = true` **above the first table** in `icm.toml` when
the public root contains a rule that should reach unanswered requests.
Restart the client to load the profile. On an ordinary lexical miss the
router returns only the indexed root in `contexte`. The selection stays
empty and the uncertainty notice remains. An oversized root is listed in
`hors_budget` and is never truncated.

No fallback is added to a command, continuation, recognized private match,
explicit domain negation or result with omitted cards. Existing scope and
selection rules take precedence. E5 routing is unchanged. An unrelated
question can still receive this root. Keep it short and public. See the
[matched measurements](../benchmark/followup/RESULTS.md).

## Lifecycle selection

`selection` decides which [declared lifecycles](library.md#lifecycle) routing applies.
It has no effect on a library without lifecycle fields.

* `dated` (default): leaves out retired statuses and cards outside their dates.
* `archive`: leaves out retired statuses only.
* `off`: ignores every field. Old cards are served without any mark.

An explicit `--as-of` always applies the dates.

## Transverse words (`auto_weak`)

At index time Core counts, for each label word, the public folders whose cards
use it. With `[auto_weak] enabled = true`, a word found in at least
`max(min_folders, share × folders)` folders can no longer select a card alone,
like a word in that card's `weak` list. Words a card lists in `tags`,
`triggers` or `required_for` are never demoted. The option is off by default;
`icm-core doctor --routing` lists the candidates either way. Measure with
`icm-core eval` before enabling it.

## Ruling a domain out (`negation`)

`[[negation_domains]]` names the words of a folder. A clause that refuses one of
them leaves the folder out.

* `local` (default) reads a negation next to the word: "not an incident",
  "without any incident", "hors incident".
* `extended` also reads "ignore the incident rules", "this doesn't concern
  incidents", "rather than incidents", "incidents excluded", "laisse les incidents de côté",
  and keeps the folder when a sentence only describes a problem: "there is
  no incident owner", "do not forget the incident", "what if I ignore an incident".

`extended` reads forms, not meaning. In a test it left the refused folder out and served
the right card for 30 of 32 requests, against 20 for `local`; on more varied sentences it
still missed a third of the refusals, and it reads "no ticket" as a refusal
even when the ticket is the problem ([results](../benchmark/causes/RESULTS.md)).

## Uncertain clauses: menu and second stage

Both apply only to a clause that ends in `incertain` with no selection, never
to a continuation, a negated domain, a clause where a private card won, or a
clause already routed.

* `hint_on_miss = true` adds `suggestions` (ids and descriptions of up to
  `hint_count` public candidates) and `suggestions_text` to the result, within
  the budget left. They are listed, never loaded: the calling agent decides
  whether to call `icm_read_section`. Hooks do not inject the menu.
* `[intents] menu = true` also lists, in that menu, the cards one of whose
  `intents` is close to the request without being close enough to load, with the
  phrasing: `- a.md#0 — Rope retirement (e.g. "the sheath is fuzzy")`. It takes
  turns with the rule texts, one line per card. On 40 test requests that name no
  card, the right one was loaded or listed for 31 with E5 (17 without the option) and 14 in
  lexical mode (9). It also shows more menus when no rule answers: 16 of 44 with E5
  instead of 10 ([results](../benchmark/causes/RESULTS.md)).
  On [new cases](../benchmark/addendum/RESULTS.md) a small model picked as many new wrong cards
  as right ones from it, so it stays off by default.
* `[fallback]` hands at most `top_k` public, non-negated candidates to a second
  stage. `command` runs your program with `{"query", "candidates", "allowed"}`
  on stdin (titles and descriptions only) and expects `{"choice": "<id>"}` or
  `{"choice": "NONE"}`. `cross-encoder` scores the candidates with a local ONNX
  reranker (needs the `e5` extra). The engine rebuilds parents and enforces the
  budget; the choice is marked `"via": "fallback"` and listed in `fallback`.
  Any error, timeout or answer outside the list leaves the clause uncertain.
  Use `icm-core distill` to turn a choice you validated into an intent.

## State and privacy

Use the same library and state arguments for indexing and every client.
These commands keep all generated state outside the library.

```sh
icm-core --library "my rules" --state "my state" index --no-catalogs
icm-core --library "my rules" --state "my state" route "Explain the release checklist"
```

Set `ICM_STATE` per client if it needs an external state directory. A single
global state shared across libraries is unsafe. The index records a hash of
the resolved library location and a snapshot of the private prefix list.
Core refuses to read or take over another library's bound index. If a folder
moved, use a fresh state path. An older unbound index requires an explicit
index operation in the original library. Index files and the final state
folder must be real files and directories.

Private prefixes are literal, case-sensitive, library-relative paths. Use
`private = ["notes/"]` for a directory, without a leading slash or dot.
After any change to these prefixes, check the intended list before running
`index` and restarting clients. A missing profile at index time means
neutral defaults with no exclusions. Keep `icm.toml` alongside the library.
The stored index is a local cache of all cards, not an access boundary.
Keep it in a trusted directory and use a separate library for each trust level.
