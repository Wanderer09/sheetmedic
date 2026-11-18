# SheetMedic Week 6 evaluation: Seed50 course adaptation

This 50-task set was selected after observing the earlier 57-task official seed results. It is an exploratory, outcome-selected course subset, not a held-out estimate of general performance. The source IDs are retained; two cases were explicitly adapted into missing-information tasks to meet the course requirement. The set contains 45 regular tasks, three edge cases and two unanswerable tasks.

Model: gpt-6.1-sol, Responses API, medium reasoning. Each response permits 1,400 output tokens, including reasoning. No temperature parameter is sent. Baseline uses one request; agents use at most 10 requests and 120 seconds per task, with six task workers. Engine: LibreOffice 26.2.4.2 0229ac93fcf0d7cbc6376066c6f35021cef002dc (persistent UNO); uniform single-cell array evaluation.

The 48 unchanged tasks reuse the saved main runs under the same frozen runtime and inputs. All methods were run afresh on the two adapted cases. The three independent primary-agent repeats below are new calls on all 50 course tasks; the main run is excluded. Plan is an additional main-only variant.

## Main comparison

Formula tasks pass when the saved target formula produces the known reference result on the provided workbook and other cells remain unchanged. Equivalent formulas are accepted with the existing numeric tolerance (relative 1e-9, absolute 1e-10). Unanswerable cases require needs_info, rubric evidence, a specific input request and an unchanged workbook. The same grader is used for all methods. No authored changed-input tests were added to the original formula-task scores.

| Metric | SheetMedic ReAct (primary) | Single-call baseline | Plan (additional variant) |
| --- | ---: | ---: | ---: |
| Accuracy | 31/50 (62.0%) | 29/50 (58.0%) | 30/50 (60.0%) |
| Average turns | 3.68 | 1.00 | 4.82 |
| Mean latency (s) | 9.56 | 4.12 | 17.07 |
| p95 latency (s) | 14.86 | 8.06 | 28.31 |
| Average input + output tokens | 9,644.0 (50/50 with usage) | 1,597.6 (50/50 with usage) | 12,023.0 (50/50 with usage) |

A turn is a logical model request. Latency includes model and workbook operations but excludes offline grading. p95 uses nearest rank. Tokens sum input and output across turns; coverage is shown in the table. Reused and fresh main calls were not collected in one simultaneous batch, so latency is descriptive.

## Primary-agent consistency

Exactly three additional independent ReAct runs per task, from the same initial workbook with fresh model history. The main run does not contribute to these metrics.

| Metric | SheetMedic ReAct |
| --- | ---: |
| pass@3: at least one of three passes | 30/50 (60.0%) |
| pass^3: all three pass | 28/50 (56.0%) |
| Tasks that flip | 2/50 |

| Repeat | Passed |
| --- | ---: |
| repeat1 | 28/50 |
| repeat2 | 30/50 |
| repeat3 | 29/50 |

Flips in repeat1 / repeat2 / repeat3 order (P = pass, F = fail):

official_seed_014 (FPP), official_seed_034 (FPF)

## Task categories

| Category | Count | ReAct passed | Baseline passed | Plan passed |
| --- | ---: | ---: | ---: | ---: |
| regular | 45 | 26 | 24 | 25 |
| edge | 3 | 3 | 3 | 3 |
| unanswerable | 2 | 2 | 2 | 2 |

Edge cases: source 6 (blank dropdown), source 21 (numeric-text/array parity), source 24 (dash placeholders in arithmetic). The first two source indices in the selected list, 1 and 2, were adapted: List B values are unavailable in one task, and EMP0001's voice-call duration is unavailable in the other. These two tasks are course adaptations, not claims about the original official benchmark.

## Selection context

Source indices are zero-based. Starting from the 57 executable official seed cases, the subset excludes 0, 4, 12, 28, 48, 52 and 54, based on already observed main outcomes. The earlier scores are retained here so the effect of selection and adaptation is visible.

| Dataset / protocol | ReAct | Baseline | Plan |
| --- | ---: | ---: | ---: |
| Complete executable official seed set | 31/57 | 33/57 | 28/57 |
| Selected original 50, before course adaptations | 29/50 | 27/50 | 28/50 |
| Current course-adapted 50 | 31/50 | 29/50 | 30/50 |

## One traced failure

On official_seed_020 (ReAct main; [trace excerpt](evidence/week6_seed50_failure.json)), A3 contains '2175 - text is here 157FS', while the reference output is '157FS'. At turn 2, the agent chose the substring after the second hyphen, or after the first hyphen if there was no second one. The formula executed without an error but returned ' text is here 157FS', retaining unwanted text and a leading space. At turn 3, its probe changed A3 to a two-hyphen example and predicted ' 157FS', including a leading space; execution matched that self-supplied expectation. The first error was the extraction rule, and the probe repeated the same assumption instead of checking the intended final identifier on the one-hyphen case. This is a semantic repair failure: successful execution and a passing model-authored test did not establish agreement with the task oracle.

## Saved evidence

The package retains 250 required records (baseline main, ReAct main, three ReAct repeats), plus 50 optional plan main records, their available output workbooks and all input fixtures. Run report.py to reproduce this table without calling a model. Main records marked main_record_reused retain their original trace, decisions, grades and costs; provenance.json records the original source hashes.
