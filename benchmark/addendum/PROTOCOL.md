# Addendum protocol · corrected scoring, fairer baselines, new cases

An independent review of [lifecycle](../lifecycle/RESULTS.md) and
[causes](../causes/RESULTS.md) found faults in their method. Their inputs, scripts,
freezes and raw data stay as they were. This addendum scores them again and tests
the claims that matter on cases nobody had run. It was written before any new
request was routed, on the engine as corrected after a separate code review.

## What the review found, and what is done about it

| Fault | Here |
|---|---|
| BM25 served one card where Core may serve several | 18 BM25 variants compared on spent data, the best one kept, extra cards counted for all |
| BM25's retry could only return the card it had already given, and was charged two lookups for it | each ranker reads its next unseen card, in its own order; only real calls are counted |
| Retries were read as a gain of the router | the same retry with an unrelated card (`placebo`), and a count of retries that brought the expected card |
| Library A was scored on 42 requests it cannot answer | scored on the 66 it can answer; the rest reported apart |
| Test negatives copied negative anchors built into the engine | one rule for copies, applied to old and new requests |
| One-sided tests | two-sided sign tests |
| A refusal counted as handled although an extra card was served | "right and nothing else" reported next to it |
| Menu judged by whether the card was listed, not by cost | end to end: pick, load, answer; a wrong card costs more than none |
| Requests with both a card and a menu were skipped by the choice | included |
| `verify` said nothing when the engine had changed since the freeze | changed files are listed, apart from the replay |

## Exploratory part: the first studies again

Everything computed from the old files is **post hoc**. It explains the published
figures and corrects them; it supports no new claim. The old test requests are
spent: they serve as development data here, and only here.

* **BM25 variant.** How the request is cut (whole, or by clause as Core does), 1, 2 or
  3 cards per part, and a floor at 0, 0.6 or 0.8 of the best score. Kept: most right
  contexts, then fewest tokens.
* **Leaked anchor.** A request that shares half its words with a built-in negative anchor,
  or whose E5 cosine with one is 0.89 or more. On the old requests this catches the
  copies and translations and no request that has an answer (the highest is at 0.875).

## New cases

* **Two handbooks with old rules**, an ice rink in English and a campsite in French:
  the composition of the first study (42 cards, 54 requests each, same families, same
  kinds of undeclared copies), all other rules and wordings new.
* **Two handbooks with phrasings**, a ferry in English and a laundrette in French: 10
  cards each; 40 situations told without any label word, 12 direct requests, 20
  unrelated and 24 near-topic requests no card answers. None is a leaked anchor: two
  were reworded for that before the freeze, before any routing.

The author is the same, knew the engine and the first results. *Never run* is not
*blind*.

## Questions and decisions

Sign tests are exact and two-sided on paired requests, threshold 0.05. There are
several of them and no correction for that: a p-value just under 0.05 is weak.

1. **Is Core better than a tuned BM25 with the same filter?** Right contexts, `dated`.
   Core is called better or worse only if p < 0.05; otherwise "no difference shown",
   whatever the raw figures. Tokens and requests with extra cards are given next to it.
2. **Does `dated` still beat `off`?** For each ranker.
3. **Do retries help, and is it the search?** The client sees the request, its context and
   its own answer, nothing else. It retries only when it said NOT FOUND. Policies:
   `none`, `next` (the ranker's next unseen card) and `placebo` (a card outside its
   first five, drawn by hash). `next` is useful if it beats `none` with p < 0.05, and the
   gain is credited to search only if it also beats `placebo` with p < 0.05.
4. **Are phrasings in the menu worth their cost?** Per request, on the cards the client ends
   up with: 1 for the right card alone, 0 for nothing, minus the penalty if a wrong card is
   there, negatives included. Worth it if the total is higher with a penalty of **2** and
   p < 0.05. Penalty 1 is given as a check, as is the share of requests without an
   answer above which phrasings cost more than they bring: 46% of these requests have
   none, which says nothing about real use.

Expected answers and families are used for scoring only. No function that decides a
retry or a pick receives them.

## Model and cost

Qwen3 1.7B (Q4_K_M, llama.cpp, temperature 0), the prompt of the first study. The menu
prompt mentions examples only when the menu shows some. One new prompt, for the
answer after a pick, was written without trying it. CPU time is measured apart for
opening the router, route, search and read, for Core and for BM25 itself, interleaved;
medians, quartiles and machine load are recorded.

## Freeze and replay

`freeze` records the hashes of these inputs, of the old files used and of the engine.
`measure`, `agent` and `cost` run once. In `verify` a changed input is an error. A
changed engine is reported on its own line, then every context is replayed and must be
identical. Without the E5 model only the lexical arms are replayed, and `verify` says
*partial*. Model answers are re-graded, not generated again.
