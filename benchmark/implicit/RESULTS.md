# Implicit requests: what the new mechanisms deliver

On 92 held-out requests over two new fictional handbooks, **no new mechanism
passed the pre-registered decision rule**, and none added a card to a request
that needed none. Hand-written intents found the right card for 2 of 32
implicit requests (lexical and E5 alike) with no loss; the evidence is too
thin (sign test p = 0.25). The candidate menu listed the right card for
**23 of the 32** implicit requests the router missed, without loading
anything. Everything stays opt-in; no default changes.

The [protocol](PROTOCOL.md) was [frozen](FROZEN.json) at 19:26:28 UTC on
28 December 2026; [measurement](observations.json) started at 19:26:34 UTC
(Python 3.12.15, SQLite 3.53.1, macOS arm64). [Summary and decisions](summary.json)
are computed from the observations. `study.py verify` replays every arm.

## Matched results

32 implicit requests (no word of the card's title or tags), 16 direct
requests, 44 negatives (16 unrelated, 16 near the domain, 12 about missing
policies). Counts are requests whose gold card was selected (positives) or
that received any card (negatives).

| Arm | Implicit found / 32 | Direct found / 16 | Unrelated with cards / 16 | Near / 16 | Missing / 12 | Estimated tokens, total |
|---|---:|---:|---:|---:|---:|---:|
| `0` lexical default | 0 | 16 | 0 | 2 | 4 | 2,182 |
| `I` intents | 2 | 16 | 0 | 2 | 4 | 2,360 |
| `H` heuristic enrich | 0 | 16 | 0 | 2 | 4 | 2,182 |
| `A` auto_weak | 0 | 16 | 0 | 2 | 4 | 2,182 |
| `IA` intents + auto_weak | 2 | 16 | 0 | 2 | 4 | 2,360 |
| `E0` E5 default | 0 | 16 | 0 | 2 | 4 | 2,128 |
| `EI` E5 + intents + anchors | 2 | 16 | 0 | 2 | 4 | 2,299 |
| `EIn` E5 + intents, no anchors | 2 | 16 | 0 | 2 | 4 | 2,299 |
| `EH` E5 + heuristic enrich | 1 | 16 | 0 | 2 | 4 | 2,212 |

The 2 near and 4 missing-policy requests with cards are the same in every arm:
the existing ranking already selects them (shared domain words). No arm lost a
card the baseline found and no arm added a wrong card to a positive request.

## Decisions (rule fixed before measurement)

* **Intents (`I`, `EI`): keep opt-in, no default.** 2 wins, 0 losses, 0
  negative violations; p = 0.25 does not meet p < 0.05. The mechanism is
  safe on this sample, not shown to be useful at its current floor.
* **Negative anchors: no measurable effect here** (`EI` equals `EIn`). The
  0.90 floor alone kept every negative out. Anchors remain on by default
  inside the opt-in intent stage, as a guard for chit-chat close to a card.
* **Heuristic enrich (`H`, `EH`): not useful.** 0 and 1 win. Phrasings mined
  from the rule's own words do not resemble how people describe problems.
  Use `enrich` with an external provider, or write intents by hand.
* **auto_weak (`A`): no effect** on these handbooks (no transverse label word).
  It stays off by default; `doctor --routing` lists candidates.
* **Menu (`M`, `EM`): useful, opt-in.** For the 32 missed implicit requests,
  the gold card was in the 3-entry menu 23 times in both modes. Menus also
  appeared on 12 (lexical) and 9 (E5) of the 44 negatives; they are listed,
  never loaded, and cost tokens only within the budget left.
* **Second stage (`[fallback]`): not measured.** No local cross-encoder or
  classifier was available without new downloads or spending. The engine path
  is covered by tests with deterministic stand-ins.

## Exploratory, after measurement (not a decision)

With E5, the best-matching intent belonged to the gold card for 28 of 32
implicit requests, but most scored between 0.85 and 0.90. Recomputed on the
spent test split, a 0.88 floor would have found 9 of 32 with no negative above
it; 0.86 would have found 20 with one wrong card and two negatives. These
figures were obtained on the test split after its use: a lower floor needs a
new frozen split before it can be claimed. The test requests also reuse rule
words more than the development requests did, which favours the menu (BM25
on the rule body) over phrasings written as symptoms.

## Limits

Synthetic handbooks of 12 single-section cards; single-clause requests; one
author for the intents and one model for the requests; one encoder. Timing,
answer quality and the second stage were not measured.
