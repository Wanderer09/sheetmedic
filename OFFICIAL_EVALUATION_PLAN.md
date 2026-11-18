# Official FoRepBench evaluation

2026-11-17. This run replaces neither historical scores nor the paused authored challenge study.

## Frozen source

- Microsoft PROSE repository revision: 8e3349ae8575c2615926b76170b287b6dddb5a73.
- seed_data.json: 59 rows; Git blob 68418fe9c1bd896cc3c521243eea9d1bb59de2a1.
- FoRepBenchmarks.json: 618 rows; Git blob 7ccf5420923759637fff3009492b7e46d5077b39.
- Preserve all source indices and original seed IDs. No authored replacement cases, intent clarifications, reference-formula repairs, or outcome-based selection.

## Compatibility before model calls

Audit every row using the same H-drive portable LibreOffice. Restore declared cell types, including blanks, dates, literal error values and embedded formulas. Preserve explicit target locations; infer a target from an embedded matching faulty formula or an assignment prefix where necessary. Otherwise use a logged empty output location outside the input/reference ranges. Record every representation normalization.

Check both faulty and reference formulas. Record parser errors, missing context, engine errors, reproduction of the published runtime error, and agreement with cached official reference results where available. Reference formulas are never silently fixed. A reference that executes with a different initial error or cached result remains in the executable set with an explicit warning. Rows whose reference cannot execute or whose context cannot be faithfully represented receive per-row exclusion reasons and no invented oracle.

The initial scalar-import diagnostic exposed implicit-intersection failures on official seed array formulas. The final audit therefore uses explicit single-cell matrix entry uniformly for faulty, reference, model trial and final formulas. This changes the calculation entry mode, not the formula expression. Preserve the initial scalar diagnostic separately and disclose this porting decision. Strip only cell-assignment wrappers (including qualified Sheet!Cell= prefixes), and add Excel's leading equals sign where the source omits it; log normalized expressions alongside the original strings.

The primary result is execution agreement with the original reference formula on the provided workbook under this engine. This is a port of the paper's Execution Match, not its original Calc.ts implementation. Preserve the existing numeric tolerance (relative 1e-9, absolute 1e-10), report exact matches separately, and compare array-output shapes/values when applicable. No synthetic changed-input checks are added to the primary benchmark. Reference answers, cached correct results and grader outputs are never sent to any model.

## Matched model evaluation

Use GPT-6.1 Sol / Responses / medium reasoning, with 1,400 output tokens per request. Single-call baseline: one request per task. ReAct and plan: current verified v2 variants, up to 10 requests and 120 seconds per task, including planning. Both receive the same engine/function contract and access to the official supporting worksheets; baseline receives full workbook context. Model-authored probes are agent tools, not replacement benchmark samples or grader-owned tests.

Official agent adapters retain workbook boundaries but defer circular-reference rejection to the common execution engine. This permits dormant conditional references present in the official formulas; the earlier app's static "any mention of target" guard would otherwise reject a runnable reference before testing. The official adapters do not impose a stricter constant-formula rule than the shared execution metric. Prompts still request formulas that calculate from workbook cells.

Freeze the compatible set, runtime implementation, model configuration and common grader before the full run. Do not tune against either official result set during this evaluation. All three methods run on every executable official sample. Retain failures, budget exhaustion and API errors in the denominator; save their traces. Resume only missing records. No rerunning quality failures to select a better answer.

## Deliverables

- A 677-row compatibility JSONL and CSV, plus every exclusion/warning with source index and reason.
- Separate seed (59) and synthetic (618) tables: source count, executable count, evaluated count, passes, accuracy among executable samples, and coverage-aware passes/original count.
- Syntax/usable-formula, can-execute, tolerance-based execution agreement and exact-result agreement; turns, latency, tokens and failures under one common grader.
- Source/code/engine fingerprints, all saved model records and output workbooks on H, reproducible report generation, and staged Git pushes.

Historical Week 6 submission files remain unchanged. The authored challenge report is outside this official benchmark and cannot be pooled into its scores.

## Authorized scope checkpoints

The seed phase completed 57 executable cases per method, with two exclusions per method recorded, and the full synthetic model phase was paused at the user's request. A subsequent request authorized only 200 synthetic cases, prioritizing official difficulty labels. The selection was frozen before synthetic model calls: all 200 are medium according to difficulty_level_human; no hard labels exist in the released file, and difficulty_level_LLM is uniformly easy. Structural complexity of the faulty formula breaks same-label ties. The exact list and provenance are in evidence/official_synthetic200_selection.json. Each method evaluates these same 200 cases once, using the seed phase's runtime and grader. The remaining 383 executable synthetic cases stay paused, and seed results are preserved.
