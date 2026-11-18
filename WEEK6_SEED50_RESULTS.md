# SheetMedic Evaluation Results

Team: Steven Wang (NetID: zywang26); Cris Liang (NetID: lb5601146)

We selected 50 tasks after reviewing the earlier results on 57 executable FoRepBench seed cases. Two tasks were adapted by removing necessary inputs. The set contains 45 regular tasks, three edge cases and two unanswerable tasks. These scores describe this selected course set.

All methods use GPT-6.1 Sol (medium reasoning) and LibreOffice 26.2.4.2. ReAct is our main agent; Plan is an additional variant. Baseline makes one model call. Agents can make up to 10 calls per task, with a 120-second limit.

We reused the main runs for the 48 unchanged tasks and reran all methods on the two adapted tasks. The three ReAct repeats are fresh runs on all 50 tasks.

## Main results

All methods use the same grader. A repair must match the reference output and leave other cells unchanged. Unanswerable tasks require a specific request for missing information without editing the workbook.

| Metric | SheetMedic ReAct | Single-call baseline | Plan |
| --- | ---: | ---: | ---: |
| Accuracy | 31/50 (62.0%) | 29/50 (58.0%) | 30/50 (60.0%) |
| Average turns | 3.68 | 1.00 | 4.82 |
| Mean latency (s) | 9.56 | 4.12 | 17.07 |
| p95 latency (s) | 14.86 | 8.06 | 28.31 |
| Average input + output tokens | 9,644.0 | 1,597.6 | 12,023.0 |

One turn means one model request. Latency includes workbook operations and excludes grading; p95 uses nearest rank. Tokens include input and output across all turns. Main runs were collected in separate batches, so timing comparisons are approximate.

## Three ReAct repeats

Each repeat starts from the original workbook with a fresh conversation. The main run is excluded from pass@3 and pass^3.

| Metric | SheetMedic ReAct |
| --- | ---: |
| pass@3: at least one of three passes | 30/50 (60.0%) |
| pass^3: all three pass | 28/50 (56.0%) |
| Tasks that flip | 2/50 |
| Repeat 1 accuracy | 28/50 |
| Repeat 2 accuracy | 30/50 |
| Repeat 3 accuracy | 29/50 |

Flips, in repeat 1 / 2 / 3 order (P = pass, F = fail): `official_seed_014` (FPP), `official_seed_034` (FPF).

## Task selection

Edge cases cover a blank dropdown (source 6), numbers stored as text (21), and dash placeholders (24). The two adapted tasks omit List B (1) and an employee's voice-call duration (2). Source indices are zero-based; full details are in `provenance.json`.

For context, the earlier scores before these adaptations were:

| Dataset | ReAct | Baseline | Plan |
| --- | ---: | ---: | ---: |
| Complete executable official seed set | 31/57 | 33/57 | 28/57 |
| Selected original 50 | 29/50 | 27/50 | 28/50 |

## Failure example

In `official_seed_020`, ReAct should extract `157FS` from `2175 - text is here 157FS`. At turn 2, it took the text after a hyphen and returned ` text is here 157FS`. At turn 3, it tested a two-hyphen example using an expected answer that still included a leading space. That test passed, so the agent kept the wrong formula. The mistake was the extraction rule; the test repeated it instead of checking the required identifier. [Trace](evidence/week6_seed50_failure.json).

Run `python report.py` in the submission folder to rebuild this report from the saved records without model calls.
