# Causes: what helps implicit and negated requests, and what does not

> **Corrected since.** An independent review found faults in the scoring below. Read it with the
> [addendum](../addendum/RESULTS.md): on new cases, phrasings in the menu bring as many wrong picks as right
> ones with a small model; 4 of the 44 requests without answer were close to built-in anchors; 3 negations
> counted as handled also got an extra card.
> The figures here are left as first published.

Both opt-in remedies passed the rule [fixed before the run](PROTOCOL.md) on test cases that
had not been run: a menu that also lists cards with a close phrasing, and negations read by
form. **Neither loads an implicit rule by itself, and no default changes.**
`study.py verify` replays every context and recomputes [summary.json](summary.json).
Frozen, then measured, on 29 December 2026.

## Implicit requests

Causes, with E5, over 40 test requests that use no word of the card's title or tags:

* The right card has the closest phrasing for **26**, and is among the three closest for **35**.
* The rule's own text ranks it first for 22, in the first three for 32.
* The router then loads 3 of them. The knowledge is there; the *confidence* is not.

**A lower floor does not separate right from wrong.** What loading the best phrasing would have done:

| Rule | Right / 40 | Wrong card | Negatives loaded / 44 |
|---|---:|---:|---:|
| floor 0.90 | 2 | 1 | 1 |
| floor 0.88 | 7 | 5 | 3 |
| floor 0.86 | 13 | 7 | 4 |
| floor 0.84 | 18 | 8 | 10 |
| 0.84, and the rule text agrees | 13 | 3 | 4 |

These figures judge the whole request; the router works clause by clause, hence 3 loaded instead of 2.

So a close phrasing is worth a look, not a load. With `[intents] menu = true`:

| Arm | Loaded | Listed | Out of reach | Menus on 44 negatives | Menu tokens, 96 requests |
|---|---:|---:|---:|---:|---:|
| lexical, rule texts only | 0 | 9 | 31 | 4 | 771 |
| lexical, **with phrasings** | 0 | **14** | 26 | 13 | 2,181 |
| E5, rule texts only | 3 | 14 | 23 | 10 | 1,177 |
| E5, **with phrasings** | 3 | **28** | 9 | 16 | 3,389 |

E5: +14, −0, p < 0.0001. Lexical: +5, −0, p = 0.03, a small effect. Loaded contexts are identical.

### Is a list enough?

One call to a local Qwen3 1.7B per menu, "pick one or none":

| Menu | Right card | Wrong card | Passed, card wanted | Card picked for a negative |
|---|---:|---:|---:|---:|
| E5, rule texts only | 3 | 0 | 18 | 0 of 10 |
| E5, with phrasings | **13** | 5 | 12 | 2 of 16 |
| lexical, rule texts only | 2 | 0 | 16 | 0 of 4 |
| lexical, with phrasings | 7 | 5 | 13 | 2 of 13 |

A small model turns 28 useful lists into 13 right picks, with 5 wrong ones. A stronger client was **not
measured**. The phrasing shown beside the title matters: on development, titles alone gave 3 right picks,
titles with phrasings 11 with the same prompt.

## Negations

| 52 routed requests | Refused folder left out, right card served / 32 | Right card kept when nothing is refused / 20 |
|---|---:|---:|
| no negation handling | 14 | 20 |
| `local` (default) | 20 | 18 |
| **`extended`** | **30** | 19 |

+11, −0, p < 0.001, the same with and without E5. Forms alone, on 72 new sentences:

| | Refusals seen / 34 | Look-alikes kept / 38 |
|---|---:|---:|
| `local` | 8 | 34 |
| `extended` | **22** | 36 |

**A third of new refusals are still missed.** The routed test uses forms close to development; the
forms-only series, more varied, is the better estimate.

### Failures found and left in place

They were seen after the test run; fixing them now would tune on the test.

* Missed refusals: "I don't care about parking", "parking is beside the point", "with the exception of
  parking", "à part le parking", "ne t'occupe pas du jardin", "plutôt le tarif que le jardin".
* "skip the honey room": an ordinary word after the domain word reads as a description, so the folder stays.
* Read as refusals by mistake: "there isn't any parking left", "sans parking, où garer le car", "pas de
  billet, il veut un remboursement". Without the meaning, "no ticket" is both.
* "le son, ça ne concerne pas l'accueil": the refusal is understood but nothing is found, since *son* is also a French
  stop word.
* The default forms miss a French elision: "pas l'équipe". The default is left as it is, on purpose: it is kept
  identical to the engine it was extracted from.

## Tried and dropped

* Loading when phrasing and rule text agree: better than a floor, still 3 wrong cards and 4 negatives
  for 13 right ones. Removed from the engine.
* First version of the extended forms: on look-alikes it did worse than the default (25 against 34 of 42), mostly by
  reading "what if I forget…" or "can we skip…" as orders. A refusing verb must now open the clause and close it.

## Limits

One author for cards, phrasings, requests, forms and engine, who knew the test cases before the
freeze: not run is not the same as blind. Handbooks of ten one-rule cards. Descriptions repeat the
titles. One encoder, one small model. Frequencies in real use are unknown.
