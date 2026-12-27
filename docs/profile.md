# Library profile (`icm.toml`)

Library-specific behaviour lives next to the library, never in the engine. Every key
is optional and unknown keys are refused.

```toml
version = 1
budget = 2000                     # default token budget
root_on_miss = false              # optional public root on lexical misses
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
