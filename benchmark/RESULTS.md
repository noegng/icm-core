# Results and interpretation (test split, 44 held-out tasks)

Raw data: `results/routing-test.json`, `results/model-test.json`. Tables recomputed by
`bench.py summarize` in `results/summary-test.md`; `bench.py verify` checks that they
match the raw data and the frozen material. Protocol: `PROTOCOL.md`; deviations:
`AMENDMENTS.md`. Run on one Apple Silicon laptop, December 2026.

## Measured

| | none | all | icm-lexical | icm-e5 | oracle |
|---|---:|---:|---:|---:|---:|
| Context tokens, median (o200k) | 0 | 1,846 | 150 | 111 | 105 |
| Context tokens, total | 0 | 81,224 | 7,695 | 5,685 | 4,325 |
| Gold sections present (45) | 0 | 45 | 43 | 41 | 45 |
| Competing sections exposed | 0 | 11 | 2 | 1 | 0 |
| Tokens injected on the 6 tasks needing no rule | 0 | 11,076 | 384 | 384 | 0 |
| Routing time, warm median | – | 2.5 ms | 1.4 ms | 91 ms | – |
| Routing time, first call in the benchmark process† | – | 2.9 ms | 4.1 ms | 682 ms | – |
| Routing time, cold in a fresh process (imports and model load)‡ | – | – | 39 ms | 1,054 ms | – |
| Whole fresh process, interpreter start included‡ | – | – | 72 ms | 1,118 ms | – |
| Model successes, automatic grader | 4/44 | 33/44 | 36/44 | 35/44 | 39/44 |
| 95 % Wilson interval | 4–21 % | 61–85 % | 68–91 % | 66–89 % | 76–95 % |
| Model successes, after manual audit* | 6/44 | 36/44 | 38/44 | 37/44 | 41/44 |
| Prompt tokens, total (Qwen tokenizer) | 2,389 | 86,077 | 10,664 | 8,597 | 7,182 |
| Prompt + completion tokens per success | 1,133 | 2,661 | 347 | 298 | 230 |
| Answer latency, median (wall) | 931 ms | 1,977 ms | 945 ms | 933 ms | 909 ms |
| Prefill time, median | 63 ms | 1,134 ms | 125 ms | 118 ms | 113 ms |

† Not the protocol's "cold": `bench.py` timed it in a process that had already
imported ICM Core and the E5 runtime. ‡ Re-measured after review, as the protocol
defines it, by `cold_latency.py` (`results/cold-test.json`, one new interpreter per
task, same selections as the frozen run); see `AMENDMENTS.md`. The `all` condition
only reads files and was not re-measured.

\* The audit (`results/audit-test.json`, `audit.py`) only re-reads automatic failures
in the "none" and "outside" categories, where the dev split had shown that the frozen
patterns can misgrade. It was done by the agent that ran the benchmark, so it is not
independent. Automatic grades remain the primary result.

Paired comparison of successes (exact McNemar, automatic grades): icm-lexical vs all,
6 tasks only ICM solved and 3 only `all` solved, p = 0.51; icm-e5 vs all, 6 vs 4,
p = 0.75. Every condition with rules beats `none` (p < 0.001). Two tasks were solved
without any rule (C01, T16): they say little about instructions.

## What the numbers support

1. **ICM sends about a tenth of the context.** Median 150 tokens instead of 1,846
   (−92 %); total prompt tokens −88 %. Prefill time follows, and median answer
   latency halves on this model (945 ms vs 1,977 ms).
2. **No loss of success on this setup, but no proven gain either.** ICM solved 36 tasks
   and `all` 33; the difference is within noise for 44 tasks. The failure modes differ:
   with `all`, the small model answered the wrong rule (T19 answered browser support for
   an Android question) or said no rule existed when it did (T18, T22); with ICM,
   failures come from omissions (T15) or from the model ignoring a rule it was given
   (T09, T11 — T11 also fails with the oracle context).
3. **Omissions are ICM's main risk.** Lexical routing missed 2 of 45 gold sections,
   E5 4. The router never selects a section that matches only in its body; a request
   phrased without any word of the card's title, description or tags is missed (T15:
   "brand red #E5484D" for the design-token rule).
4. **E5 did not help here.** It was more precise (0.75 vs 0.52) but recalled less and
   costs 90 ms per warm call and about 1.1 s in a fresh process, which a hook launched
   per prompt pays every time (lexical: 72 ms). On an English handbook of 27 cards, lexical
   routing is the better default.
5. **False injections are small but real.** Three of six requests needing no rule got
   100–170 tokens: "write a haiku" matched "Write the postmortem", "HTTP 404" matched
   the API errors card, "naming convention for Kafka topics" matched feature-flag
   naming.
6. **When ICM injects nothing, the global rules are not delivered either.** The root
   rule "if no rule covers the question, say so" reached the model with `all` (both
   out-of-library questions answered "no rule"), but not when ICM selected nothing
   (O02: the model invented a cloud region). The `oracle` condition has the same
   blind spot: its gold list is empty on the two out-of-library tasks, so it injects
   nothing and fails both (0/2, even after audit). It is a ceiling for retrieval, not
   for these two tasks.

## Estimates (not measured)

* Cost scales with tokens: at a price dominated by input tokens and **without prompt
  caching**, ICM costs roughly 1/7 of `all` per successful task on this benchmark
  (347 vs 2,661 tokens). No price was measured; no dollar figure is given.
* With provider prompt caching, a static "all instructions" prefix is cached across
  turns while ICM's context changes per request, so the real cost gap is smaller than
  the token gap. By how much depends on the provider and the session shape.
* `all` grows linearly with the handbook; ICM stays under its 2,000-token budget. This
  handbook is small (1,846 tokens), so the token savings here are a lower bound.

## Unknown

* Frontier models: a 1.7B local model is easily confused by long contexts; larger
  models may close the gap in success for `all` (or not).
* Real requests and real handbooks: tasks and library were written by the author of
  ICM; about half the requests are paraphrases, but tailoring cannot be ruled out.
* Multi-turn agent sessions, tool use and code changes: only single-turn answers were
  graded.
* Variance: one run, temperature 0, one seed.

## Follow-ups suggested by the results

* Option to always include the root `CONTEXT.md` (finding 6).
* Treat common verbs ("write", "add", "use") as weak words in English (finding 5).
* Body-only matches as a low-confidence fallback, measured on a new split (finding 3).

These would change the engine and therefore need a new held-out split to be evaluated;
the current test split is now spent.
