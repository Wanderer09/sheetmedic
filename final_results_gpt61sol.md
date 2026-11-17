# SheetMedic final evaluation

Model: gpt-6.1-sol. Recalculation: libreoffice LibreOffice 26.2.4.2 0229ac93fcf0d7cbc6376066c6f35021cef002dc (persistent UNO).
API: Responses. Reasoning effort: medium. Per-response output limit: 600 tokens, including reasoning tokens. The model does not support temperature. This report applies the corrected grader to the frozen model outputs.

Each method ran once on the same 205 tasks. The agent workflows shared the same limit of 6 model requests per task. Accuracy is the fraction of tasks that passed the shared execution checks or missing-information rubric.

| Metric | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted |
| --- | ---: | ---: | ---: | ---: |
| Accuracy | 201/205 (98.0%) | 200/205 (97.6%) | 204/205 (99.5%) | 188/205 (91.7%) |
| Average turns | 2.86 | 3.91 | 1.00 | 3.38 |
| Mean latency (s) | 5.64 | 9.55 | 2.65 | 8.47 |
| p95 latency (s) | 6.95 | 12.34 | 4.31 | 11.84 |
| Average tokens | 2,299.7 (205/205 with usage) | 3,441.7 (205/205 with usage) | 389.5 (205/205 with usage) | 2,348.1 (205/205 with usage) |

| Task group | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted | Number of tasks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Frozen Week 6 | 47 | 45 | 49 | 49 | 50 |
| Authored extension | 154 | 155 | 155 | 139 | 155 |
| Unanswerable | 25 | 26 | 26 | 15 | 27 |

## Offline rescoring

Grader: clarification-v2-float-8ulp. All 820 saved decisions and output workbooks were rescored with one shared grader. Visible outputs and hidden-input checks were recalculated locally. No model calls or new model tokens were used. Task data, reference answers, original traces and workbooks were verified unchanged by SHA-256 fingerprints.

Clarification checks now accept direct input questions and equivalent wording such as 'twice', 'Should ...?' and 'Does ...?'. They require a question/request about the relevant missing input or choice and retain the rubric's required alternatives/diagnosis. These are deterministic English rubric checks, not an LLM judge. Outside-target float values allow up to eight ULPs of serialization rounding; integers, text, cell types and formulas still compare exactly. Calculated-output tolerances and reference checks were not changed.

| Score version | SheetMedic scoped ReAct | SheetMedic plan-test-replan | Single-call baseline | SheetAgent adapted |
| --- | ---: | ---: | ---: | ---: |
| Original automatic score | 193/205 | 188/205 | 190/205 | 178/205 |
| Corrected score | 201/205 | 200/205 | 204/205 | 188/205 |

Offline scoring took 78.72 seconds, excluding engine startup. Turns, latency and token metrics in the main table remain those of the original model runs. The original scores are retained in each rescored record under original_grading. See [the rescoring audit](evidence/gpt61sol_rescore_audit.json) for all changed decisions and remaining failures. The earlier model's uncorrected scores are historical and should not be used as a controlled model comparison against this corrected table.

The separate 50-task safety evaluation used the earlier gpt-4.1-mini and Excel configuration. Its score is not a new safety measurement of this model run. See [the saved safety report](safety_v2_results.md) for every failure.

The SheetAgent comparison uses the pinned upstream Planner and Informer prompts with a local read-only SQL interface and a restricted workbook action interpreter. The optional Retriever is disabled. Its numbers describe this adaptation.

The authored tasks include templates with different inputs. Their aggregate pass rate describes this benchmark and does not estimate performance on independent spreadsheet tasks. Visible recalculation can validate execution while still missing semantic errors that only appear on changed inputs.
