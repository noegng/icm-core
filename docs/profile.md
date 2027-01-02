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
atlas3 = false                    # opt-in Atlas 3 v3 lexical precision filter (strict boolean)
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
kind = "none"                     # none, command, cross-encoder or logistic
command = []                      # kind = "command": program and arguments
model_dir = ""                    # kind = "cross-encoder": model.onnx + tokenizer.json
model = ""                        # kind = "logistic": validated JSON model file
mode = "fallback"                 # kind = "logistic": fallback (default) or select (opt-in)
top_k = 5
timeout = 2.0
min_score = 0.5                   # cross-encoder default; overrides logistic prob_threshold only if set
margin = 0.1                      # cross-encoder default; overrides logistic margin_ratio only if set

[[cwd_hints]]                     # hooks: add a word when the client runs in a folder
path = "../events"                # relative to the library
append = " event"
unless = '\bevents?\b'
exceptions = [
  { path = "../events/planning", unless = '\bregister\b' },
  { path = "../events/planning/archive" },
]
```

A folder hint applies to its resolved directory and descendants. Exception
paths also resolve from the library, not from the hint directory. In this
example, planning stays neutral unless the prompt contains “register”.
The archive always stays neutral. Every matching exception must allow the
hint. Omitting its `unless` or leaving it empty always suppresses the hint.
Patterns search the current prompt case-insensitively, including earlier
appends. The parent’s `skip_prefix` and `unless` still take priority.
Exceptions affect only their own hint and cannot extend its scope.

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

## Lexical precision filter (`atlas3`)

Put `atlas3 = true` **above the first table** in `icm.toml` to enable the
Atlas 3 v3 filter (strict boolean, default `false`). It runs in lexical mode
only, on ordinary automatic selections, using the full request and visible
public card titles only, before supplements, context assembly and budgeting,
while keeping candidate order and scores unchanged.

Commands, `required_for` and scoped obligations, parent rules, explicit
`--private` access, intent matches, fallback choices and E5 routing are
preserved. A rejected card is never re-injected through `bundle`,
`root_on_miss`, `fallback` (`mode = "fallback"`), or `hint_on_miss` (including
sibling sections of the same card path).

`atlas3 = true` cannot be combined with `[fallback] kind = "logistic"` and
`mode = "select"`; that combination is rejected explicitly at profile
validation, schema validation and runtime. Default `mode = "fallback"` remains
compatible.

**Limit on identical titles:** Atlas 3 matches aliases at the card level and
tracks occupied spans, so if two distinct public cards share the exact same
title, only the first card in path order owns that match span; the second card
is not targeted separately for scope exclusion. Keep public card titles
distinct when using `atlas3 = true`.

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

Lexical routing recognises direct instructions such as “Do not open
‘Cloud Atlas’” and “Ne pas détailler les étapes de « Marées côtières »”.
A quoted name must match a public card title in full, ignoring case,
accents and extra spaces. This works without front matter or a profile.
The instruction covers all sections of that title and can name several
quoted titles together, including after “instead of” or “plutôt que”.
A distinct request can still select the same card.
For example, “Skip ‘Cloud Atlas’, then summarise ‘Cloud Atlas’” keeps it.
An unrelated miss cannot bring the declined title back through a hint
or a fallback. `--explain` lists the excluded section prefixes even for a
standalone refusal.

Both profile modes recognise direct instructions about a configured domain,
such as “Do not list the steps for incidents”. A separate request can still
ask for the incident timeline. Commands and independent required rules
still apply. Ordinary domain exclusions like “not an incident” keep the
scope and parsing of the selected profile, even inside a question.
For verbs such as “remove” and “avoid”, the object matters. “Remove the
incident guide” declines the guide. “Remove the incident from the queue”
and “Avoid incidents in the guide” still ask about incidents.

For a recognised instruction, the router checks punctuation, conditions
and the object of the neighbouring clause. It keeps a possible reference
in “Do not open ‘Cloud Atlas’?”, “Skip incidents, unless requested” and
“Ne liste pas les étapes de « Marées côtières », applique-les”. In
“Skip ‘Cloud Atlas’. Summarise it in ‘Field Notes’”, “it” refers back to
the atlas. In “Skip ‘Cloud Atlas’. Use ‘Field Notes’ for it”, the second
request names a different object, so the atlas stays excluded.

These are French and English patterns with limited vocabulary. Unquoted
titles alone, paraphrases, nested quotations, distant pronouns and complex
conditions can be missed. Identically named cards cannot be distinguished
by title. This handling does not change semantic routing or raw search.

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
  reranker (needs the `e5` extra). `logistic` loads a pure-stdlib L2 logistic
  JSON model (`model`, resolved relative to the library if relative; symlinks
  refused; max 1 MB; strict finite-number and schema validation). By default,
  `logistic` uses the `prob_threshold` and `margin_ratio` stored in `model.json`
  so the `cross-encoder` defaults (`0.5` / `0.1`) never silently override them;
  explicit `min_score` (between 0 and 1) / `margin` (`>= 0`) entries in `icm.toml` override them.
  With `mode = "fallback"` (default), `logistic` runs only on uncertain clauses
  and picks the single top candidate if `prob >= prob_threshold` and
  `prob - second_prob >= margin_ratio` (when `margin_ratio > 0`).
  With `mode = "select"` (explicit opt-in, allowed only for `kind = "logistic"`
  and incompatible with `atlas3 = true`),
  it scores the full pool of eligible public candidates on non-pinned,
  non-private-blocked clauses (keeping `best` plus any candidate within
  `margin_ratio` of `best` when `margin_ratio > 0`), after the same privacy,
  negation, manual, ambiguity and trigger filters. Distributional statistics
  (IDF, DF, average length) are computed strictly on admissible public sections
  and cached per excluded prefix set on each `Router` instance.
  In `mode = "select"`, automatic intent matching (`_intent_match`) is bypassed
  (weak intents are still checked for `hint_on_miss` when `[intents] menu = true`
  and no card is selected), and `withheld` continues to check retired cards with
  the base deterministic router. Receipts hash `icm.toml`, not the external model
  file (same as `cross-encoder`).
  The engine rebuilds parents and enforces the
  budget; the choice is marked `"via": "fallback"` and listed in `fallback`.
  Any error, timeout or answer outside the list leaves the clause uncertain.
  Use `icm-core distill` to turn a choice you validated into an intent.

## State and privacy

Use the same library and state arguments for the first CLI request and every client.
See [automatic updates](library.md#automatic-updates) for routine changes.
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

## Optional compact context

A library author can supply reviewed alternatives in `icm.toml`. Omit the
table to keep the original allocation. A single-line nonblank label is
required. Help defaults to the empty string (disabled). Whitespace-only help is invalid. Forms default to an
empty table. Keys are exact section IDs or parent CONTEXT.md IDs, never paths
to open. Example configuration before adding forms:

```toml
[compact]
label = "Short form"
help = "Details with /help NAME."
```

For each `[compact.forms."guide/card.md#0"]` or
`[compact.forms."guide/CONTEXT.md"]`, set `text` and `digest`. Compute the
lowercase hex digest with Python after reviewing the exact indexed body and
replacement, without headings added by the router:

```python
import hashlib, json
data = json.dumps([key, body, text], ensure_ascii=False, separators=(",", ":"))
digest = hashlib.sha256(data.encode("utf-8")).hexdigest()
```

This checks freshness only. Authors remain responsible for preserving every
restriction and for keeping private information out of public forms. A stale
digest leaves the full body in place. Invalid settings reject the profile.

Only missing obligations trigger another allocation. Required blocks go
first in stable order, initially at full length, then with all certified
alternatives. Optional cards stay full. The counted marker belongs to the
first source. The response lists substituted IDs in `compact`. If obligations
still overflow, the original refusal or partial full-length answer stands.
When scopes alone overflow before ranking, only lexical routing without a
fallback may proceed, to avoid starting inference. Ranking and direct reads
always use the original bodies.

For an overflowing command list or unknown mode, nonempty help enables a
header, hint and all visible names on one line. The result carries
`compact = ["/help"]`. Known-mode help keeps its original behavior.
