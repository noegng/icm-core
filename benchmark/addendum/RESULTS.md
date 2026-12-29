# Addendum: what holds from the first two studies, and what does not

On new cases two claims hold, two are not shown and one was a wrong reading. The rules were
[fixed before the run](PROTOCOL.md), on 29 December 2026, with the corrected engine.

| Claim | Verdict |
|---|---|
| Leaving out old rules before ranking matters more than the ranker | **Holds.** Core 53 → 96 of 108 contexts right, BM25 52 → 96, none lost |
| No private rule served | **Holds**, all arms |
| Core ranks better than BM25 | **No difference shown.** Tuned BM25 with the same filter: 96 against 96 (2 wins, 2 losses, p = 1) |
| Retries show what the router adds | **Wrong reading.** An unrelated card helps about as much |
| Phrasings in the menu are worth showing | **Not with this small model.** More right picks, as many new wrong ones |

`study.py verify` replays every context, checks each retry card, re-grades the stored
answers and recomputes [summary.json](summary.json). All sign tests below are two-sided.

## Core against a tuned BM25

New handbooks, old rules included, filter `dated`, 108 requests.

| | Right | Right and nothing else | With extra cards | Estimated tokens |
|---|---:|---:|---:|---:|
| Core, lexical | 96 | 74 | 34 | 8,954 |
| Core with E5 | 97 | 74 | 34 | 8,562 |
| BM25, tuned | 96 | 72 | 34 | 8,579 |
| BM25 of the first study (one card) | 94 | **91** | **16** | **7,486** |

* The tuned variant (whole request, up to 3 cards scoring at least 0.6 of the best) was
  chosen on the first study's requests, where it gets **99**, against 97 for Core and 92
  for the one-card BM25 that study used.
* **One card is the cleaner answer** for single questions: fewer extra cards, fewer tokens. It
  misses past and refused rules (14 of 22, against 22 of 22 for the others).
* Two undeclared copies per handbook still cause nearly every eligibility error. No filter sees them.
* **A fault found and left in place.** "Smallest size for children, without the helmet rule" makes Core
  serve 18 cards. Once the refused word is removed, "rule" is left alone as a clause, and every card
  has a "Rule" heading. Fixing it now would tune on the test.

## Retries

The client retries only when it answered NOT FOUND. Qwen3 1.7B, 108 requests.

| | No retry | Next unseen card | Unrelated card | `next` over `none` | `next` over unrelated |
|---|---:|---:|---:|---|---|
| Core | 62 | 74 | 71 | +12, −0 (p = 0.0005) | +3, −0 (p = 0.25) |
| Core with E5 | 60 | 69 | 72 | +9, −0 (p = 0.004) | +1, −4 (p = 0.38) |
| BM25, tuned | 59 | 64 | 68 | +5, −0 (p = 0.06) | +1, −5 (p = 0.22) |

* **No gain came with the expected card.** Out of 26 gains with `next`, not one had just read it. The card was
  already in the first context: asking again is what helped this model.
* So retries are useful here, at 1.75 times the tokens for Core, but **cannot be credited to search**.
* Do not read Core 74 against BM25 64 as a better ranking. BM25 lists only cards that share a word, so it
  had something new to read 22 times, against 60. With an unrelated card it retries 62 times and gets 68.
* Without retries: Core 62, BM25 59 (4 wins, 1 loss, p = 0.38).
* 18 of Core's 60 retries followed a NOT FOUND that was right. The client cannot know.
* Not tested: asking again with no card added.

## Phrasings in the menu

96 new requests: 40 situations told without a label word, 12 direct, 44 no card answers.

| Final cards | Right card alone / 52 | Wrong card / 52 | Card for a request without answer / 44 | Model tokens | Score, wrong costs 1 | costs 2 |
|---|---:|---:|---:|---:|---:|---:|
| E5, rule texts only | 18 | 6 | 3 | 5,102 | 9 | **0** |
| E5, with phrasings | **27** | 11 | 7 | 10,084 | 9 | −9 |
| lexical, rule texts only | 12 | 3 | 2 | 2,442 | 7 | **2** |
| lexical, with phrasings | 18 | 8 | 3 | 6,179 | 7 | −4 |

* **Not worth it by the fixed rule**: 10 requests better, 10 worse with E5; 6 and 6 lexical (p = 1).
  If a wrong card costs as much as a right one brings, phrasings lose above 46% of requests without an answer. If it
  costs twice as much, they never win on these requests.
* The listing gain is real but smaller than first reported: with E5, 23 of the 40 situations loaded or listed, against 9.
  The first study had 31 against 17. What fails is the choice, made here by a very small model. A stronger one was not measured.
* Final answers follow: 17 of 52 right with phrasings against 12, and 3 answers instead of 1 where there was none to give.

## The first studies, scored again

Post hoc, from their raw files. Nothing was run again except the BM25 variants.

| First study said | Corrected |
|---|---|
| Library A: 47 right answers of 108 for Core | 47 of the **66** it can answer. Contexts: 65 of 66 for every arm |
| (not said) | On the 42 it cannot answer, A still served a card for 32 with `dated`, 39 without |
| BM25: 230 lookups, 0 retries | **169** lookups. It searched 61 times, found nothing new and was charged for a read |
| Core `dated`: 60 answers before retry, 66 after | All 6 gains had the expected card in the first context. 18 of 60 retries followed a right NOT FOUND |
| 44 requests without answer, test split | 4 are copies or close versions of anchors built into the engine. On the 40 left, menus open for 16 with E5 phrasings and 10 without: same as before |
| 49 of 52 negations handled with `extended`, 38 with `local` | **46** and **35** with nothing else served. The same 3 requests get an extra card in every arm |
| `extended`, +11 | Holds on these routed cases, written close to the development ones. On freer sentences it saw 22 refusals of 34. One author, not blind |
| Lexical phrasings +5, one-sided p = 0.03 | Two-sided p = 0.06: not shown |
| Filter steps, one-sided | All still under 0.05 on two sides; the weakest, BM25 `dated` over `archive`, is at 0.008 |

## Cost of each operation

Median CPU in ms, quartiles in brackets, new handbooks. The machine was busy (load 10 to 19), arms interleaved.

| | Lexical Core | BM25 | Core with E5 |
|---|---:|---:|---:|
| Open the router | 0.75 [0.67, 0.80] | same | 0.89 [0.81, 1.02] |
| Route | 0.24 [0.20, 0.33] | 0.09 [0.07, 0.15] | 8.6 [7.8, 10.8] |
| Search | 0.11 [0.10, 0.18] | 0.05 [0.04, 0.10] | 8.8 [7.8, 10.0] |
| Read a card | under 0.01 | same | under 0.01 |

The first study charged BM25 with Core's route time. The difference is about 0.15 ms: it changes no conclusion,
since one model call takes about 0.2 s. Its 90 to 110 ms per E5 route are right for a full request: a separate check
gave 82 ms, about 70 of them spent verifying the model file's hash on every request, not routing.

## Engine changes and replay

`verify` lists the engine files changed since each freeze, apart from the replay. Since the lifecycle and causes
freezes, 11 and 10 files changed. Both studies still replay byte for byte, so their contexts do not depend on the changes.

A later review changed one more engine file, `coverage.py` (`doctor --coverage` only). `verify` now names it for this
addendum too, and every context, E5 included, is still identical.

## Two faults left in the frozen script

A second review found them in `study.py`, which stays as it was run. [`sensitivity.py`](sensitivity.py) corrects both
beside it and measures what they change. This check is post hoc.

| Fault | Corrected | Effect on this addendum |
|---|---|---|
| BM25 cut by clause left a refused folder out of the refusing clause only: "boots and helmet, without safety" still served the helmet | refused in one clause, out of all, as in Core | Two variants score higher on the spent requests: `clause` k=2 from 95 to 97, k=3 from 95 to 98, both without a floor. **The same variant is chosen** (whole request, k=3, floor 0.6: 99) |
| The menu prompt spoke of examples if any menu line held a parenthesis | only if a line ends with a phrasing of its own card | None of the 91 menus gets another prompt |

The 432 measured BM25 contexts and the 324 retry decisions are the same. Had any other corrected variant been
chosen, Core would still not differ from it on the new cases: 92 to 98 right against 96, p between 0.48 and 1.

New runs should take `FIXED` and `menu_prompt` from `sensitivity.py`, not the functions of `study.py`.

```sh
python3 -I benchmark/addendum/sensitivity.py verify   # skips only the leaked anchor check without E5
```

## Limits

* Costs were measured in five seconds on a busy machine: read them as orders of magnitude. Opening the router was timed
  once for Core and BM25 together.

* Same author as the engine and the first studies. The new cases had never been run, but were not written blind.
* The new handbooks copy the shape of the first ones: same families, same share of old copies. This
  repeats the result; it does not widen it.
* Sixteen sign tests on contexts and retries, four on menus, no correction for their number.
* One model of 1.7B parameters. No conclusion here about larger ones.
* The negation forms were scored again, not tested on new sentences.
