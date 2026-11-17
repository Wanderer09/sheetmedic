# SheetMedic comparison on 100 tasks

Model: gpt-4.1-mini-2025-04-14. Recalculation: excel 16.0.19426.
Each method ran once per task. Latency includes workbook operations and excludes offline grading. Task success uses calculation outputs on visible and changed inputs or a clarification rubric.

| Metric | SheetMedic scoped ReAct | Single-call baseline |
| --- | ---: | ---: |
| Accuracy | 93/100 (93.0%) | 92/100 (92.0%) |
| Average turns | 2.61 | 1.00 |
| Mean latency (s) | 2.78 | 1.27 |
| p95 latency (s) | 4.08 | 1.77 |
| Average tokens | 2,058.6 (100/100 with usage) | 411.9 (100/100 with usage) |

| Task group | SheetMedic scoped ReAct passed | Baseline passed | Count |
| --- | ---: | ---: | ---: |
| Frozen Week 6 | 46 | 47 | 50 |
| Authored extension | 47 | 45 | 50 |

Only the agent passed 4 tasks. Only the baseline passed 3.

The authored extension uses template families with several data variants. This evaluation describes behavior on these tasks rather than independent estimates for every variant.
