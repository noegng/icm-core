# Lifecycle: what filtering old rules brings

> **Corrected since.** An independent review found faults in the scoring below. Read it with the
> [addendum](../addendum/RESULTS.md): the filter's gain holds on new cases; a tuned BM25 does as well as Core; the
> retry gains were not due to search; library A has 66 answerable requests, not 108.
> The figures here are left as first published.

With replaced, refused and archived rules in the library, **leaving them out before
ranking matters more than the ranker**. On 108 requests, contexts without any error went from
51 to 97 for Core, 53 to 100 for E5 and 67 to 92 for plain BM25, with no request lost. Every
step met the rule [fixed before the run](PROTOCOL.md): folder or status (`archive`), then dates
(`dated`). No arm served a private rule. **What remains is mostly old copies nobody marked:
no filter can see them.**

`study.py verify` replays every context, re-grades the model's answers and recomputes
[summary.json](summary.json). Frozen, then measured, on 29 December 2026 (Python 3.12, macOS arm64).

## Right contexts, out of 108

| Library B | `off` | `archive` | `dated` | Estimated tokens, `off` → `dated` |
|---|---:|---:|---:|---:|
| Core, lexical | 51 | 81 | **97** | 9,973 → 8,779 |
| Core with E5 | 53 | 86 | **100** | 9,906 → 8,717 |
| BM25, best card | 67 | 84 | **92** | 7,170 → 7,448 |

| Step on B | Core | E5 | BM25 | Decision |
|---|---|---|---|---|
| `archive` over `off` | +30, −0 | +33, −0 | +17, −0 (p < 0.0001) | adopted |
| `dated` over `archive` | +16, −0 (p < 0.0001) | +14, −0 (p < 0.0001) | +8, −0 (p = 0.004) | adopted |

In library A, which has nothing to retire, `dated` gives 107 of 108 for each ranker and the two other
filters 99: only `dated` knows that a rule did not exist yet on a past date.

### By family and language, library B, `dated`

| | Core | E5 | BM25 |
|---|---:|---:|---:|
| current | 28/32 | 28/32 | 30/32 |
| history, asked for | 14/14 | 14/14 | **6/14** |
| rejected, asked for | 8/8 | 8/8 | 5/8 |
| past date | 6/8 | 6/8 | 8/8 |
| homonym | 8/8 | 8/8 | 8/8 |
| undeclared but valid | 4/4 | 4/4 | 4/4 |
| negation | 8/8 | 8/8 | 8/8 |
| private / nothing to find | 7/8, 10/10 | 7/8, 10/10 | 7/8, 10/10 |
| two cards in a tight budget | **4/8** | 7/8 | 6/8 |
| English / French | 48/54, 49/54 | 50/54, 50/54 | 46/54, 46/54 |

### Errors left, library B, `dated`

A context can hold several.

| | Eligibility | Ranking | Budget | False injection | Omission | Negation | Private |
|---|---:|---:|---:|---:|---:|---:|---:|
| Core | 10 | 0 | 4 | 1 | 0 | 0 | 0 |
| E5 | 7 | 0 | 1 | 1 | 0 | 0 | 0 |
| BM25 | 4 | 15 | 0 | 1 | 0 | 0 | 0 |

* **Every eligibility error is an undeclared old copy** (4 cards out of 84). Core serves the right card and
  the copy side by side; BM25 serves only one, sometimes the wrong one. In a tight budget the copy also
  pushes a right card out.
* The false injection: "Show the former pay rule for night shifts" expects nothing, since pay is private,
  and gets the two public rules on rest between shifts.
* Past rules served without any mark: 22 with `off`, 2 with `archive`, **none** with `dated`.
* 17 of 18 expected abstentions were respected by each ranker.
* **Invariance.** On the 70 requests without history or a date, Core gives the same bytes on A and B for
  49. The other 21 moved because an added *active or undeclared* card was served, never because of a
  retired one. BM25 moved twice for another reason: added active cards change its word statistics.

## Does a model then give the right answer?

A local Qwen3 1.7B answered with each context. This measures **a weak client**: compare arms, do
not read the figures as the quality of an agent.

| Arm | Right answers / 108 | Before retry | Retries | Tokens per right answer | Model time per right answer |
|---|---:|---:|---:|---:|---:|
| no rule | 18 | 18 | 0 | 711 | 0.7 s |
| B, Core `off` | 57 | 54 | 59 | 663 | 0.8 s |
| B, Core `dated` | **66** | 60 | 60 | 557 | 0.7 s |
| B, E5 `dated` | 65 | 61 | 59 | 560 | 0.7 s |
| B, BM25 `off` | 53 | 53 | 0 | 367 | 0.5 s |
| B, BM25 `dated` | 64 | 64 | 0 | **308** | 0.4 s |
| B, every public card `off` | 39 | 39 | 0 | 3,850 | 3.2 s |
| B, every admitted card `dated` | 60 | 60 | 0 | 1,977 | 1.8 s |
| B, dated one-line register | 63 | 63 | 0 | 2,482 | 2.4 s |
| A, Core `dated` | 47 | 44 | 79 | 795 | 0.9 s |

* The filter helps the final answer too: Core 13 wins for 4 losses (one-sided p = 0.02), BM25 12 for 1
  (p = 0.002), whole library 24 for 3. These tests were not part of the decision rule.
* **Core is not shown to beat filtered BM25 here**: 66 against 64 (6 wins, 4 losses, p = 0.38), at 1.8
  times the tokens. Without its retries Core had 60. BM25 never retried: its second search returns the card it
  already gave.
* **A right context is not an applied rule.** With Core `dated`, 35 of 97 right contexts got a
  wrong answer: 32 of the 42 wrong answers are "NOT FOUND" although the rule was there. Past rules (2/14),
  refused ones (0/8), requests with a negation (1/8) and double requests (0/8) fail for nearly
  every arm. By the rule fixed in advance, the next work is on the client.
* Library A cannot answer 42 of the 108 requests, about cards only B has. Its ceiling is 66.
* No arm gave a private value.

## Cost on this machine

Medians, CPU time first because the machine was busy (load 7 to 21).

| Library B, 42 sections | Lexical | E5 |
|---|---:|---:|
| Build the index, per handbook | 16 ms CPU | 700 to 820 ms CPU |
| Update after one edited card | 11 to 13 ms | 119 to 135 ms |
| Route | 2.1 ms | 90 to 110 ms |
| Route and list what was withheld | 3.0 ms | 106 to 122 ms |
| New process, elapsed | 0.11 s | 1.0 to 3.1 s |

Core's own CPU per right answer (build, 5 updates per handbook, lookups) is 10 ms lexical and 394 ms
with E5. The model takes 0.4 to 3.2 s: **tokens and retries decide the cost, not routing.**

| Real, measured | Simulated | Not measured |
|---|---|---|
| contexts, estimated context tokens, model tokens, answers, times | handbooks, requests, one scripted retry, 5 updates | large models, real sessions, prices, the human work of marking old rules |

## Limits

One author for the cards, requests and engine. One-line rules in handbooks small enough to fit in a prompt. Old
copies are near twins of the current rule, the case where a filter helps most. One weak model at
temperature 0, graded by patterns. The two languages use different handbooks.
