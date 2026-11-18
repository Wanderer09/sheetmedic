# SheetMedic agent iteration

Date: 2026-11-17. All new model runs use gpt-6.1-sol. Existing course submission files and historical results stay frozen.

The engineering target is for both ReAct and plan-test-replan to beat the single-call baseline under one shared grader. This is an empirical target, not permission to change grades to obtain a preferred ranking.

## Protocol fixed before the pilot

- Build 12 development tasks and 24 held-out tasks from six declared challenge families: mixed-format monetary amounts, progressive tier pricing, overnight work durations, cross-sheet FX aggregation, incomplete weighted records, and effective-date contract lookup. These are authored stress tests, not FoRepBench or independent real-world samples. Define the split using variant IDs before any model run. Never select held-out cases according to baseline outcomes.
- Use development outputs to revise prompts/tools. Do not inspect held-out model outputs or change the shared scoring rules after the held-out run. If another iteration is needed after inspecting it, label that set development and build a fresh validation set.
- Every method gets the same question, workbook, supported function list and calculation-engine identity. The baseline gets the complete workbook in one request. Agents get previews and tools with access to all declared supporting sheets. No method sees references, expected answers or grader-owned changed-input tests.
- Keep the original execution-based grader and output tolerances. Extend hidden-input edits to support qualified cross-sheet addresses. Materialize baseline workbooks without engine resaving, matching the agents and avoiding unrelated serialization changes. Do not use clarification keywords to manufacture an advantage: the new challenge set consists of exact calculation tasks.
- Add an agent-owned counterfactual probe tool. The model specifies its own edited inputs and optional expected value; this tool cannot access the grader's private tests. Failed or untested final proposals can return to the agent within the original total request/time budget.
- Same GPT-6.1 Sol / medium reasoning and 1,400 output-token cap per response; single-call baseline gets one request and agents get at most 10, including the planning request. Record all calls, tokens, errors and latency. Report the additional computation explicitly.
- Success requires strictly more passed tasks for **each** agent than the baseline on the complete fixed held-out split, with all denominators retained. Also report family breakdowns and concrete initial-failure-to-correction traces. A stress-test result is not a replacement score for the earlier 205-task benchmark.
- Check reference outputs and changed-input cases with the same H-drive portable LibreOffice before model calls. Store temporary files, fixtures, logs and caches on H. Push code/protocol first and results as later stages. Keep credentials outside Git.

## Work sequence

1. Implement reference-checked challenge generator and common three-method runner.
2. Implement verified ReAct and planned variants, with scope-correct cross-sheet reads and model-authored probes.
3. Run the development split, diagnose failures, and iterate without touching the validation split.
4. Freeze code/protocol, run the full held-out split, and report the actual outcome. Use an additional repeat if the observed margin needs a stability check.
