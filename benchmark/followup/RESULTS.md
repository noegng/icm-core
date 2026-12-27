# A public root on misses, only by choice

In 16 questions about missing policies, the default lexical router sent
nothing. The root fallback supplied the handbook's instruction to acknowledge
gaps on all 16. It also sent the root on **28 additional unrelated requests**
and on 20 unresolved requests that needed specific cards. Use `root_on_miss`
only when that general guidance justifies the overhead. This experiment
measured context delivery. We did not test whether a model followed the rule.

## Matched results

120 requests across two new fictional handbooks. Each arm saw the same 60
required card occurrences on 52 positive requests and 68 requests needing
no card. Of the latter, 16 needed only the root and 52 needed nothing.
The [protocol](PROTOCOL.md) was [frozen](FROZEN.json) at 05:59:54 UTC on
27 December 2026. [Measurement](observations.json) started at 06:00:02 UTC.
[Summary and decisions](summary.json) are computed from those observations.

| Arm | Cards found / 60 | Omissions | Negative requests with cards / 68 | Exact card sets / 120 | Outside with root alone / 16 | Unnecessary roots / 52 | Estimated tokens, total | Warm µs, median [Q1, Q3] |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Default | 40 | 20 | 18 | 82 | 0 | 18 | 3,851 | 51 [45, 60] |
| R | 40 | 20 | 18 | 82 | 16 | 46 | 5,931 | 62 [57, 67] |
| W | 38 | 22 | 0 | 98 | 0 | 0 | 2,384 | 49 [44, 56] |
| B | 56 | 4 | 22 | 94 | 0 | 22 | 5,292 | 63 [58, 73] |
| RW | 38 | 22 | 0 | 98 | 16 | 46 | 5,114 | 63 [58, 69] |
| RB | 56 | 4 | 22 | 94 | 16 | 46 | 6,721 | 66 [59, 76] |
| WB | 54 | 6 | 4 | 110 | 0 | 4 | 3,825 | 65 [59, 76] |
| RWB | 54 | 6 | 4 | 110 | 16 | 46 | 5,904 | 69 [61, 78] |

Each negative card injection consisted of one card. No arm failed a guard.
Tokens are estimates for delivered context only. Times describe the Python
prototypes on macOS arm64, Python 3.15.2, SQLite 3.54.1, five repetitions on
an open router. Excludes startup, index loading, client and model costs.
Small timing differences are not evidence of faster production routing.

## Decisions fixed by the protocol

* **R — opt in.** 16 wins, 0 losses on outside questions (8 per book,
  paired exact p = 0.000031). Card sets unchanged. The extra 2,080 estimated
  tokens break down into 520 for outside questions, 910 for unrelated
  requests and 650 for unresolved body requests. The two roots cost 32 and
  33 estimated tokens. A longer root can cost more. Turning off R in the full
  stack removes all 16 outside deliveries while keeping the same cards.
* **W — reject global weak verbs.** 18 wins, 0 losses on the 20 verb controls
  (p = 0.0000076). Two genuine requests lost their only label cue, 'add' in
  S05 and 'write' in P03, in every paired comparison. Removing W from the
  full stack recovers those two at the cost of 18 false injections.
* **B — reject automatic body fallback.** 16 wins, 0 losses on 20 body
  requests (p = 0.000031). A unique consecutive word pair also selected an
  irrelevant rule in four controls (S37, S38, P37, P38), including a request
  to translate “brass latch”. Removing B from the full stack loses 16 useful
  cards and removes those four false injections.

The contrasts pass the prespecified primary significance threshold of
0.05 / 3. The row-level rejection rules prevent a net aggregate gain from
hiding new errors. These p-values describe a synthetic challenge set with
shared labels and correlated examples. The same author wrote the handbooks,
requests and variants. The sample deliberately overrepresents difficult
cases. No claim follows about real traffic, other languages, E5, task success
or money.

## Reproduce without overwriting anything

From the Core directory, with Python 3.11+ and SQLite FTS5, run

```sh
python3 -I -B benchmark/followup/study.py verify
python3 -I -B scripts/run_tests.py
```

The first command validates frozen input hashes, recomputes 960 contexts
and checks all statistics against the recorded data. The second compares
all 240 native default and R results to the frozen prototypes. The original
run records the pre-integration engine hashes. Replaying a newer engine
tests equivalence on this sample, not source identity. The freeze and
measurement commands are single-use. The previous benchmark and all its
raw files remain separate. Use fresh inputs for a new hypothesis.
