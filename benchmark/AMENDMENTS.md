# Amendments after the freeze

Append-only. Each entry: UTC time, what changed, why, and which results were re-run.

## 2026-12-26T23:18:05Z · observations on the dev split, before any test run

No change to the library, the tasks, the patterns, the engine or the harness.

1. The `all` context is 1,846 o200k tokens, below the 2,000-token ICM budget: the
   library is smaller than a real handbook, so token savings on this benchmark are a
   lower bound and `all` faces little dilution.
2. The abstention pattern accepts a hedged invention ("... does not specify any
   particular format"). Test patterns stay frozen; answers of the `outside` category
   are audited by hand and the audit is reported next to the automatic grade.
3. The router never selects a section that matches only in its body, without a word
   of its title, heading, description or tags (dev task D05). Expect omissions on
   paraphrased test requests. The engine is unchanged to keep parity with the
   reference installation.

## 2026-12-26T23:25:51Z · after the test run

No change to material, harness or automatic grades. Added `results/audit-test.json`
and `audit.py`: manual re-reading, by the agent that ran the benchmark, of every
automatic failure in the "none" and "outside" categories (announced in the previous
entry). Seven failures were misgraded by the frozen patterns (correct mutex and 404
answers, four correct abstentions). Audited counts are reported next to, never
instead of, the automatic ones.

## 2026-12-27T00:00Z · after the independent review

No change to material, harness, raw results or grades. An independent review found:

* **Cold latency did not follow the protocol.** `bench.py routing` timed the first
  route of each task in the benchmark process, where ICM Core and the E5 runtime
  were already imported. Added `cold_latency.py` and `results/cold-test.json`: one
  new interpreter per task and backend, prebuilt index, selections identical to the
  frozen run. `RESULTS.md` keeps the old figures, relabelled, next to the new ones.
* **The oracle is not a ceiling on out-of-library tasks.** With an empty gold list it
  injects nothing, not even the root rule, and fails O01 and O02. Stated in
  `RESULTS.md`; the condition is left as frozen.
* **Count error in the previous entry.** The audit flipped eleven (condition, task)
  automatic failures to successes, on four tasks (N01, N03, O01, O02), not "seven".
  The audited totals in `RESULTS.md` were computed by `audit.py` and were already
  right.

