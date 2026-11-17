# SheetMedic Week 6 evaluation

Model: gpt-4.1-mini-2025-04-14. Formula engine: excel 16.0.19426. Temperature 0.2, at most 6 model turns per agent run, 4 concurrent tasks.

## Main comparison

Each method ran once on the same 50 tasks. A turn is one logical model request. Latency includes workbook operations and excludes offline grading. p95 uses the nearest-rank method. Average tokens include input and output for runs with complete API usage.

| Metric | SheetMedic ReAct | Single-call baseline |
| --- | ---: | ---: |
| Accuracy | 45/50 (90.0%) | 47/50 (94.0%) |
| Average turns | 3.06 | 1.00 |
| Mean latency (s) | 2.85 | 1.46 |
| p95 latency (s) | 4.11 | 2.03 |
| Average tokens | 1,563.4 (50/50 with usage) | 444.3 (50/50 with usage) |

## Agent consistency

Three additional fresh agent runs per task. The main comparison run is excluded.

| Metric | SheetMedic ReAct |
| --- | ---: |
| pass@3 (at least one pass) | 47/50 (94.0%) |
| pass^3 (three passes) | 44/50 (88.0%) |
| Tasks that flip | 3/50 |

Flips in repeat order (P = pass, F = fail).

t08 (PFF), t30 (FPP), t49 (PFP)

## Failure analysis

On task t43 (agent main run, [saved trace excerpt](evidence/week6_t43.json)), the agent proposed a formula that guarded both zero denominators but changed the original numerator references from B2 and B3 to B3 and B4. In turn 2, try_formula returned 0 on the original sheet because C3 was zero and C4 was blank. Both the candidate and reference returned 0 under those inputs, so the check could not distinguish them. The agent accepted the candidate. With C3 changed to 6 during grading, the repair used B3 and returned 1/6 instead of the expected B2 / 6 = 1/3. The first error was changing the numerator references, and the visible trial did not exercise the branch where that change mattered.
