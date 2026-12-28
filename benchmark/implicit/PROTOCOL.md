# Implicit-intent protocol · intents, anchors, auto_weak, enrich, menu

Does a card's list of implicit phrasings (`intents`) deliver the right rule for
requests that share no word with the card's title or tags? Does it, or any other
new mechanism, inject a card into requests that need none? This is a retrieval
experiment: no language model answers, no API, GPU or money. It cannot measure
answer quality or the second stage (`[fallback]`), for which no local
cross-encoder or classifier is available here; the candidate menu is measured
instead.

## Material and authorship

Two new fictional handbooks (a harbour ferry, a bicycle workshop), twelve
single-section cards each in four folders, plus a six-card greenhouse handbook
for development. Every card has a title, tags, one rule and five intents.

* The intents were written with the cards, before any test request existed,
  as an author or an LLM compiler would write them.
* The 92 test requests were written by a different model (Gemini Neon), which
  received the cards **without their intents** and the stratum instructions
  below, and confirmed it read nothing else. The requests are kept verbatim.
* The 23 development requests were written by the experimenter for the
  greenhouse handbook only.

Per test handbook: 16 `implicit` requests (one card, no word of its title or
tags, router tokenizer), 8 `direct` requests (a title or tag word), and 22
negatives: 8 `unrelated`, 8 `near` (domain vocabulary, no rule asked) and 6
`missing` (real domain questions no card answers). Requests are single
clauses. Validation refuses duplicates, unknown cards, gold on negatives,
overlap between splits, verbatim intents or rules and label words in an
implicit request.

## Arms

Temporary library and index per handbook and arm, no real profile, budget
2,000, standard-library token estimator. Lexical: `0` default, `I` front
matter intents, `H` heuristic `icm-core enrich` (tags, weak, intents compiled
from the rules), `A` `auto_weak`, `IA`, `M` default plus `hint_on_miss`. E5
(pinned multilingual-e5-small): `E0`, `EI` intents with the default negative
anchors, `EIn` intents without anchors (ablation), `EH` heuristic enrich,
`EM` menu. The engine constants (`INTENT_COSINE` 0.90, `ANCHOR_MARGIN` 0.02,
`INTENT_MARGIN` 0.01, `INTENT_DICE` 0.6, `INTENT_LEAD` 0.2) were set before
the development run and left unchanged by it.

## Outcomes and decision

For each arm against its baseline (`0` or `E0`): wins (gold found, not by the
baseline), losses (the reverse), negative violations (a negative request that
gets a card while the baseline gave none) and new wrong cards on positive
requests. A mechanism is **eligible** only with zero losses, zero violations,
zero new wrong cards, at least one win and a one-sided sign test p < 0.05.
An ineligible mechanism stays opt-in and documented as such; no default
changes either way. For menu arms: how many missed positives list their gold
card, and how many negatives receive a menu.

## Freeze and replay

`study.py freeze` records SHA-256 hashes of this protocol, the inputs, the
harness and the engine sources, with the UTC time. `measure` refuses a changed
input or engine, writes `observations.json` and `summary.json` once, then
replays. `verify` replays every arm and compares every selection, context
hash, token count, menu and the summary. Timing is not measured.

## Amendment before freeze

After the test requests arrived, the validator refused `bike-060` because it
counted the stop word "the" of a title as a label word. The check now uses the
router's tokenizer. No request was changed; no constant was changed.

## Limits

Synthetic handbooks, single-clause requests, one encoder, one author for the
intents, one model for the requests. The experimenter saw the test requests
when they arrived (constants were already fixed). Intents are written by hand
here; the heuristic compiler is measured separately (`H`, `EH`).
