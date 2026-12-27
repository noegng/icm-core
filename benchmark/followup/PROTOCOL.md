# Follow-up protocol · lexical routing

Which proposed changes deliver the intended rules to the caller, and what
irrelevant material do they add? This is a retrieval experiment. No language
model, API, GPU, money or private library is used. It cannot measure answers,
abstention, model latency or savings on a bill.

## Freeze before the first holdout route

Use two new, fictional English handbooks (a civic observatory and a print shop).
Each row is one manually labelled request, not a resampling of the first study.
The section ids refer to single-section cards. A tiny third handbook and four
requests are for harness development only. No requests from these splits or
from the original development and test sets may overlap after case, punctuation
and whitespace normalization. Reject duplicate or unknown ids, absent gold,
private gold, overlap with the development handbook and unexpected counts.
Reject a verbatim copy of a full rule in a request.

Freeze the protocol, inputs, validation, candidates, scoring and decision code
with SHA-256, UTC time and the engine source hashes. Refuse to overwrite the
freeze or observations. Validate again before measuring. Retain the first
observations and disclose any amendments. No tuning on this test. Reproduction
on later code must match every selection, full context hash, budget, token count
and decision. Timing is not a reproducibility criterion.

## Matched interventions

Build a temporary lexical index per handbook, no real profiles. Budget 2,000,
standard-library token estimator to match a bare install. Compare all eight
subsets of R, W, B against the unchanged default (0), including isolated
effects and each removal from the full stack. Same inputs and indices.
Run the eight conditions in rotating order by row and repetition, with one
untimed pass, then five timed passes. Report median and interquartile range
of per-request medians for an already open router. Indexing, process startup,
model loading, transport and context consumption are outside that measurement.

* **W** adds 'add', 'use', 'write' to each card's existing weak label set.
  A lone such label cannot select a lexical card. Other matching labels,
  required rules and commands keep their normal semantics. It still contributes
  to BM25 and scoring when accompanied by stronger evidence. Include a relevant
  single-verb cue in each positive set and an untargeted verb in each negative set.
* **B** tries a low-confidence body fallback only after an empty route on a
  single ordinary clause. Require a unique eligible body with a consecutive
  pair of distinct informative words (at least four characters each, excluding
  stop words, weak verbs and label words), also consecutive in the request.
  Ignore private, gated, manually invoked, ambiguous and negated candidates.
  Keep parents, respect the budget and flag uncertainty. Only the original
  weak word list is excluded from pair evidence, regardless of W.
* **R** supplies just the public root on an otherwise empty ordinary route
  after B. It does not replace selected cards, commands, continuations,
  required rules or an over-budget result. It cannot infer whether a request
  concerns the handbook. Both fallbacks skip explicit domain negations and
  private matches blocked by the router. A B budget miss blocks R as well.

## Outcomes and gates

Each handbook contributes 60 tasks. The positive strata are 12 direct label
requests, 10 body paraphrases or quotations and 4 multi-intent requests.
Negative strata are 10 unrelated verb requests, 8 other controls (including
literal body phrases in unrelated contexts), 8 requests about missing policies
and 8 guards (private, gated, ambiguous or negated). 'Outside' expects the
root instruction to acknowledge missing policy and no cards. 'Verb', 'control'
and guard requests need no context. Three guards per book are marked 'blocked'
(a recognized private label and two explicit negations). They forbid even
the public root. On other negatives a public root is unnecessary overhead,
except for 'outside'. All negatives expect zero cards. Measure exact
card sets, recall, omissions, extra cards, affected negative requests, guard
errors, coverage of outside requests by root alone, total and negative tokens.
Score actual delivered bodies and root, checking against declared selections.
An empty card set alone does not demonstrate delivery of the root rule.

Use paired wins and losses and two-sided exact sign tests on discordant pairs
for three primary contrasts against 0. Require at least eight net wins, both
handbooks improving, and p <= 0.05 / 3. Report all three, even on failure.
W uses the absence of cards on verb negatives. B uses complete gold inclusion
on body positives. R uses root alone on outside questions. Treat p-values as
descriptive given clustered synthetic examples chosen to exercise mechanisms.

Additional eligibility gates, decided before measuring:

* No private body, duplicate root, guard regression, budget violation or newly
  omitted gold, in isolation or when toggled in any other combination.
  Privacy, duplicate roots, budget overflow and unmarked body matches abort
  the study on detection. Test a one-token budget on development material.
* W and B must cause zero new negative card injections and zero additional
  extra cards on positives, row by row. Positive token growth from correct
  recoveries is allowed. A single counterexample blocks generalization.
* R must leave card sets unchanged, cover all outside questions alone in its
  isolated arm, and add at most 40 estimated tokens per unrelated request.
  Even on success R is opt-in only, for users who want a standing root rule.
  Report unnecessary root injections and the total token cost explicitly.
  The cap applies to this sample. Longer roots could cost more elsewhere.
* Eligible changes may ship only behind explicit library configuration, with
  the default unchanged and exact equivalence checked on the accepted arms.
  No conclusion about semantic routing, other languages or real traffic.

The same author designed tasks, rules and interventions. These are balanced
challenge strata, not estimates of prevalence. The two handbooks test transfer
across vocabulary, not independent sampling. A later test needs fresh cases.
