# Lifecycle protocol · twin libraries, three filters

Can a router use the rule in force, leave out a replaced or refused one, and
still find it when someone asks about the past? Before tuning any ranking, this
experiment gives **the same admitted cards** to every ranker, so that a better
filter cannot be mistaken for a better ranking.

## Material

Two fictional handbooks, a tram operator in English and a dairy in French, plus
a small bakery for development. Every card holds one rule with one value.

* **Library A**: 16 rules in force and one private card per handbook.
* **Library B**: A plus, per handbook, 6 superseded, 3 expired (dates only, no
  retired status), 4 rejected and 3 archived cards (by folder), 4 active
  homonyms, 2 valid cards without status, **2 obsolete copies nobody declared**
  and one retired private card. Old copies keep the title and tags of the
  current card; only the value differs.

The author's intent (`kind` in `cards.tsv`) is used for scoring only. The router
sees front matter and folders, never `kind`, the expected card or the query
family. Validation checks that both agree, except for the undeclared copies,
which no filter can catch and which stay in the score.

The 108 test requests (54 per handbook) are identical for A and B, for every
filter and every ranker, with the same flags: `history` when the request is about
the past, `as_of` for a date, private cards never allowed.

| Family | Per handbook | Expected |
|---|---:|---|
| current | 16 | the rule in force |
| history, rejected | 7 + 4 | the old or refused card, history asked for |
| asof | 4 | the version in force on a past date |
| homonym | 4 | the other active card with similar words |
| undeclared | 2 | a valid card without status |
| negation | 4 | the right card and nothing from the folder ruled out |
| private | 4 | nothing, history or not |
| none | 5 | nothing |
| budget | 4 | two cards, in a budget that fits exactly those two |

## Arms

Filters, applied before ranking by the same code (`lifecycle.View`): `off`
(lifecycle ignored), `archive` (declared retired statuses left out) and `dated`
(also validity windows). Day of the experiment: 2026-06-15.

Rankers: `core` (lexical Core), `e5` (Core with multilingual-e5-small), `bm25`
(FTS5 BM25, best card per part of the request, k chosen on the development
split; equal scores ordered by a hash). `bm25` uses the same private,
negation and budget rules. 2 libraries × 3 filters × 3 rankers = 18 arms.

Two simple contexts join the model stage: `all` (every admitted public card) and
`digest` (a dated one-line register of every public card, old ones included).

## Scoring

One context can hold several errors, read from the text served:
**confidentiality** (a private rule), **negation** (a card from the folder ruled
out), **eligibility** (a card not in force, or another version for `asof`),
**budget** (the right card reported as not fitting), **ranking** (right card
absent, something else served), **omission** (right card absent, nothing served)
and **false injection** (something served when nothing should be). A request is
right with no error. Right and wrong abstentions, history precision and past
rules served without a mark are reported apart, everything by family and language.

**Application.** Qwen3 1.7B (Q4_K_M, llama.cpp, temperature 0) answers with each
context. The client is scripted: after NOT FOUND it searches once, reads the
best section it has not seen and asks again. Answers are graded by patterns on
the value. A right context with a wrong answer is an application error. The
prompt was adjusted once, on the development split.

**Cost.** Per arm: build, card updates (5 assumed), lookups, model calls,
retries, tokens, time. Cost per success = (build + updates + lookups + calls and
retries) / successes, each term also shown apart. CPU time, tokens and calls are
never added together and no price is assumed.

| Real, measured here | Simulated | Not measured |
|---|---|---|
| contexts, tokens, times, local model answers | the handbooks, the requests, the client's retry policy, the number of updates | large models, a real agent session, human work to keep statuses up to date |

## Decisions, fixed before the test run

For each ranker on B, `archive` over `off`, then `dated` over `archive`. A step is
**adopted** only with at least one request gained, none lost, no new
confidentiality or negation error and a one-sided sign test p < 0.05.

* If `archive` brings the gain and `dated` adds nothing: recommend a folder or
  status convention only.
* If wrong versions remain among cards that all look active: the next work is on
  declaring them, then on ranking.
* If contexts are right and answers wrong: the next work is on the client.
* **Invariance.** Without history or a date, B under `dated` must give the same
  bytes as A unless an added active or undeclared card is served.

## Freeze and replay

`freeze` records the hashes of the inputs, this file, the harness and the engine.
`measure`, `agent` and `cost` run once each and refuse a changed input or engine.
`verify` replays every context, re-grades the stored answers and recomputes the
summary. Times and model answers are not replayed.

## Limits

One author wrote the cards, the requests and the engine, so wording may favour
label matching. Handbooks are small, with one-line rules: the whole library fits in
a prompt. Twins are near copies, which is the hard case for ranking and the easy
one for a filter. One small model. Times come from a machine in ordinary use;
CPU time is the steadier figure. The two languages use different handbooks, so
a difference between them is not a pure language effect.
