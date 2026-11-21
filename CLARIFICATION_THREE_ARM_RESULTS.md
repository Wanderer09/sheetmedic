# SheetMedic 三组交互对照

同一 GPT‑6.1 Sol、12 份初始任务、LibreOffice 和评分器。两种 agent 共用一套脚本化回复。单次 baseline 从已有运行取原问题的输出，按相同场景重评。ReAct 沿用上一轮记录。Replan 新跑一次。

| 方案 | 需澄清题通过 | 明确对照通过 | 总通过 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens | 得到回复后通过 | 明确题仍提问 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 单次 baseline · 原问题 | 1/8 | 3/4 | 4/12 (33.3%) | 1.00 | 3.74 | 9.88 | 1,933.0 (12/12 with usage) | — | — |
| ReAct · 按需问用户 | 5/8 | 3/4 | 8/12 (66.7%) | 3.00 | 8.71 | 16.36 | 9,344.6 (12/12 with usage) | 4/4 | 1 |
| Replan · 按需问用户 | 7/8 | 3/4 | 10/12 (83.3%) | 4.67 | 15.70 | 23.05 | 13,906.9 (12/12 with usage) | 7/7 | 1 |

## Replan 逐题记录

| 题号 | 结果 | 是否收到用户回复 | 是否调用 revise_plan |
| --- | --- | --- | --- |
| `official_synthetic_009` | 通过 | 是 | 是 |
| `official_synthetic_185` | 通过 | 是 | 是 |
| `official_synthetic_244` | 通过 | 是 | 是 |
| `official_synthetic_281` | 通过 | 是 | 否 |
| `official_synthetic_432` | 失败 | 否 | 否 |
| `official_synthetic_537` | 通过 | 是 | 否 |
| `official_synthetic_567` | 通过 | 是 | 是 |
| `official_synthetic_459` | 通过 | 是 | 否 |
| `official_synthetic_125` | 失败 | 否 | 否 |
| `official_synthetic_181` | 通过 | 否 | 否 |
| `official_synthetic_196` | 通过 | 否 | 否 |
| `official_synthetic_452` | 通过 | 否 | 是 |

12 题来自回看原实验后的定向选取。每种方案只有一次结果，适合展示澄清行为。课件要求的 200 题准确率和重复运行指标需另纳入最终评测。耗时未计入真人回复等待。
