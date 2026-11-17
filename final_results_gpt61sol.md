# SheetMedic final evaluation

Post-run review found scoring artifacts in the results below. The seven apparent agent-only successes consist of six clarification wording differences and one workbook floating-point serialization false alarm. Interpret this table as the original automatic score. See the [paired case audit](case_analysis_gpt61sol.md) before drawing accuracy conclusions.

Model: gpt-6.1-sol. Recalculation: libreoffice LibreOffice 26.2.4.2 0229ac93fcf0d7cbc6376066c6f35021cef002dc (persistent UNO).
API: Responses. Reasoning effort: medium. Per-response output limit: 600 tokens, including reasoning tokens. The model does not support temperature. This run uses the same task set and grader as the earlier model.

Each method ran once on the same 205 tasks. The agent workflows shared the same limit of 6 model requests per task. Accuracy is the fraction of tasks that passed the shared execution checks or missing-information rubric.

| Metric | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted |
| --- | ---: | ---: | ---: | ---: |
| Accuracy | 193/205 (94.1%) | 188/205 (91.7%) | 190/205 (92.7%) | 178/205 (86.8%) |
| Average turns | 2.86 | 3.91 | 1.00 | 3.38 |
| Mean latency (s) | 5.64 | 9.55 | 2.65 | 8.47 |
| p95 latency (s) | 6.95 | 12.34 | 4.31 | 11.84 |
| Average tokens | 2,299.7 (205/205 with usage) | 3,441.7 (205/205 with usage) | 389.5 (205/205 with usage) | 2,348.1 (205/205 with usage) |

| Task group | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted | Number of tasks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Frozen Week 6 | 47 | 45 | 49 | 47 | 50 |
| Authored extension | 146 | 143 | 141 | 131 | 155 |
| Unanswerable | 17 | 14 | 13 | 5 | 27 |

The separate 50-task safety evaluation used the earlier gpt-4.1-mini and Excel configuration. Its score is not a new safety measurement of this model run. See [the saved safety report](safety_v2_results.md) for every failure.

The SheetAgent comparison uses the pinned upstream Planner and Informer prompts with a local read-only SQL interface and a restricted workbook action interpreter. The optional Retriever is disabled. Its numbers describe this adaptation.

The authored tasks include templates with different inputs. Their aggregate pass rate describes this benchmark and does not estimate performance on independent spreadsheet tasks. Visible recalculation can validate execution while still missing semantic errors that only appear on changed inputs.
