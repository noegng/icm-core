# Causes protocol · why implicit and negated requests fail

The [implicit benchmark](../implicit/RESULTS.md) found 2 of 32 implicit requests,
and default negations only see a "not" glued to the domain word. This bench looks
for the causes on **new development cases**, then measures two opt-in remedies once
on cases that were not run before. No earlier benchmark, freeze or result is changed,
and no case of theirs is reused.

## Material

Four new fictional handbooks of ten one-rule cards, each with four phrasings
(`intents`): a climbing gym (EN) and a library (FR) for development, a beekeeping
club (EN) and a cinema (FR) for the test.

| Part | Development | Test |
|---|---:|---:|
| implicit: no word of the card's title or tags | 40 | 40 |
| direct | 12 | 12 |
| unrelated / near the domain, no rule answers | 20 / 24 | 20 / 24 |
| negation, folder refused (`drop`) / only looks refused (`keep`) | 32 / 20 | 32 / 20 |
| forms alone, `drop` / `keep`, no routing | 60 / 80 | 34 / 38 |

For the negation part, every card carries its domain as a tag, as many authors do;
a refused word can then reach the cards it refuses.

## What development showed

* The best phrasing belongs to the right card for 30 of 40 implicit requests, and
  to one of the first three for 37. The 0.90 floor lets 3 through.
* **No lower floor is safe.** At 0.88: 10 right, 3 wrong cards, 4 negatives loaded.
  Requiring the rule text to agree (0.84): 14 right, 1 wrong, 1 negative. A first
  version of that rule in the engine loaded cards for 5 requests that should have
  had none or another one. **It was removed**; the score stays in `causes`.
* The remedy kept is therefore a list, not a load: `[intents] menu = true` adds
  the cards with a close phrasing (E5: 0.84, and 0.03 over the closest anchor;
  lexical: one shared informative word) to the candidate menu, with the phrasing.
* A list of titles was not enough for a small local model: 3 right picks. With the
  phrasing shown: 11. With the prompt changed once: 20, at the price of 5 cards
  picked for negatives.
* Negations: `negation = "extended"` judges each mention by its form. The first
  version read 23 of 30 refusals and only 25 of 42 look-alikes, worse than the default
  on the latter (34). After a rewrite, a **second series of forms, written before it was
  run**, gave 15 of 30 refusals (default 8) and 37 of 38 look-alikes (default 31).
  The missed forms were then added. Round 3, in the test, was written after that
  and not run before the freeze.

## Arms

Implicit, lexical (`L`) and E5 (`E`): `0` no phrasing; `M` phrasings and the menu as it
was (rule texts only); `MI` the menu also lists close phrasings. Negation, lexical
and E5: `off`, `local` (default forms), `extended`.

## Decisions, fixed before the test run

`MI` against `M`: a request is won when its card is loaded or listed. `extended` against
`local`: won when the wanted card is served and nothing from a refused folder is.
**Adopted as a documented option** only with at least one win, no loss, no new
harm (a wrong card loaded; a refused folder served or a wanted card dropped) and a one-sided
sign test p < 0.05. No default changes, whatever the result.

Menus shown on negatives, menu tokens, the alternatives (floors, agreement) on the test
split and the picks of a local model (Qwen3 1.7B, one call per menu) are reported without a
decision.

## Freeze and replay

`freeze` records the hashes of the inputs, this file, the harness and the engine; `measure` and
`choose` run once and refuse a changed input. `verify` replays every context and
recomputes the summary; the model's picks are re-graded, not replayed.

## Limits

**One author wrote the cards, the phrasings, the requests, the forms and the engine**,
and knew the test cases while developing: they were not run, but they are not blind.
The forms measure FR and EN sentences someone thought of, not their frequency. Card
descriptions are only their titles, which is harsher than a real library.
