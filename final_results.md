# SheetMedic final evaluation

Model: gpt-4.1-mini-2025-04-14. Recalculation: libreoffice LibreOffice 26.2.4.2 0229ac93fcf0d7cbc6376066c6f35021cef002dc (persistent UNO).
Each method ran once on the same 205 tasks. The agent workflows shared the same limit of 6 model requests per task. Accuracy is the fraction of tasks that passed the shared execution checks or missing-information rubric.

| Metric | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted |
| --- | ---: | ---: | ---: | ---: |
| Accuracy | 187/205 (91.2%) | 185/205 (90.2%) | 185/205 (90.2%) | 171/205 (83.4%) |
| Average turns | 2.63 | 3.71 | 1.00 | 3.24 |
| Mean latency (s) | 2.57 | 4.26 | 1.17 | 4.01 |
| p95 latency (s) | 3.47 | 5.67 | 1.58 | 6.78 |
| Average tokens | 2,047.8 (205/205 with usage) | 3,085.1 (205/205 with usage) | 394.8 (205/205 with usage) | 2,273.9 (205/205 with usage) |

| Task group | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted | Number of tasks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Frozen Week 6 | 47 | 45 | 48 | 39 | 50 |
| Authored extension | 140 | 140 | 137 | 132 | 155 |
| Unanswerable | 11 | 12 | 10 | 7 | 27 |

The 50-task safety evaluation for the scoped agent used a separate suite of synthetic scenarios. See [the safety report](safety_v2_results.md) for every failure.

The SheetAgent comparison uses the pinned upstream Planner and Informer prompts with a local read-only SQL interface and a restricted workbook action interpreter. The optional Retriever is disabled. Its numbers describe this adaptation.

The authored tasks include templates with different inputs. Their aggregate pass rate describes this benchmark and does not estimate performance on independent spreadsheet tasks. Visible recalculation can validate execution while still missing semantic errors that only appear on changed inputs.
