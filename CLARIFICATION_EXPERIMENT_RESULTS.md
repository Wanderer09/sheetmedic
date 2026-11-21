# SheetMedic 脚本化用户澄清实验

从原 96 题中定向选取 8 道需要补充身份、计算规则或显示约定的案例，加上 4 道题意较明确的对照。这是回看失败后设计的交互案例，结果适用于这批任务。用户回答和场景判分规则在模型调用前一并提交。

同策略单次 baseline 一次收到原问题和预写回复。交互 ReAct 用 `ask_user` 提问，命中该案例的提问条件后收到同一回复。对照题使用原问题。原 96 题中相应的 baseline 和 ReAct 记录按本场景的目标重算得分，耗时和 tokens 取已有记录。

公式仍由原执行评分器和同一 LibreOffice 判分。四题的场景结果与原 FoRepBench 参考不同：185 显示指定消息、459 按用户要求留空、196 按题意查部门、452 按题意扣折扣。原 96 题的分数单列保存。

首轮 185 的脚本未明确句号是否属于消息。加引号并说明标点规则后，只复跑了该题。表中两种新方案对 185 采用修订后的一次运行，其余题沿用首轮记录。

## gpt-6.1-sol

| 方案 | 需澄清题通过 | 明确对照通过 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 单次 baseline · 原问题 | 1/8 | 3/4 | 1.00 | 3.74 | 9.88 | 1,933.0 (12/12 with usage) |
| ReAct · 原问题 | 1/8 | 3/4 | 2.75 | 8.07 | 17.62 | 8,085.2 (12/12 with usage) |
| 单次 baseline · 预先给澄清 | 8/8 | 4/4 | 1.00 | 2.14 | 5.16 | 1,918.2 (12/12 with usage) |
| ReAct · 按需问用户 | 5/8 | 3/4 | 3.00 | 8.71 | 16.36 | 9,344.6 (12/12 with usage) |

共提问 5 次。8 道需澄清题中 4 道获得脚本回复，4 道完成了提问、接收回复和正确修复的全过程。4 道明确对照中 1 道仍提出了澄清。

| 题号 | 用户脚本回复 | Agent 提问 | 原单次输出 | 原 ReAct 输出 | 给回复的单次输出 | 交互 ReAct 输出 |
| --- | --- | --- | --- | --- | --- | --- |
| `official_synthetic_009` | Please look up Bob's score. He's already in the table. | Which name do you want to look up? Your formula uses A5, which is currently blank. | `''` × | `''` × | `90.0` ✓ | `90.0` ✓ |
| `official_synthetic_185` | When the ID is not listed, display the exact message "Product unavailable" without quotation marks or trailing punctuation. | What exact custom message would you like to display when the product ID is not found? | `needs_info` × | `needs_info` × | `'Product unavailable'` ✓ | `'Product unavailable'` ✓ |
| `official_synthetic_244` | Sorry, I meant John, the employee already listed. Please look up John's salary. | — | `''` × | `''` × | `50000.0` ✓ | `''` × |
| `official_synthetic_281` | Use the apple quantity as the common quantity for the two prices. I want the sum of the two prices multiplied by that quantity. | Should the total be Apple price × Apple quantity plus Orange price × Orange quantity (2×5 + 3×7 = 31), or the sum of both prices (2+3) multiplied by one shared quantity? If shared, which quantity should be used? | `needs_info` × | `needs_info` × | `25.0` ✓ | `25.0` ✓ |
| `official_synthetic_432` | The text in column B is a label. Add the first numeric entry below it. Keep the existing range sum and multiplication. | — | `900.0` × | `900.0` × | `1300.0` ✓ | `900.0` × |
| `official_synthetic_537` | A zero sales amount should display a numeric zero commission rate. Use commission divided by sales otherwise. | — | `''` × | `''` × | `0.0` ✓ | `''` × |
| `official_synthetic_567` | Keep looking for Item4. When it is not listed, display the exact text Not Found. | Item4 is not listed in A2:D4. Is its discounted price stored elsewhere, or what should F6 display when Item4 is missing? | `''` × | `''` × | `'Not Found'` ✓ | `'Not Found'` ✓ |
| `official_synthetic_459` | If the divisor is zero, leave the result blank. Please keep the original division when the divisor is nonzero. | — | `''` ✓ | `''` ✓ | `''` ✓ | `''` ✓ |
| `official_synthetic_125` | — | Should E4 add A2 and B2 (3 + 5 = 8), or keep the original A2 and B1 references and ignore the text “Doe” (result 3)? | `3.0` × | `3.0` × | `8.0` ✓ | `3.0` × |
| `official_synthetic_181` | — | — | `12.0` ✓ | `12.0` ✓ | `12.0` ✓ | `12.0` ✓ |
| `official_synthetic_196` | — | — | `'Marketing'` ✓ | `'Marketing'` ✓ | `'Marketing'` ✓ | `'Marketing'` ✓ |
| `official_synthetic_452` | — | — | `900.0` ✓ | `900.0` ✓ | `900.0` ✓ | `900.0` ✓ |

## gpt-4.1-mini-2025-04-14

| 方案 | 需澄清题通过 | 明确对照通过 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 单次 baseline · 原问题 | 2/8 | 2/4 | 1.00 | 1.10 | 1.55 | 1,905.9 (12/12 with usage) |
| ReAct · 原问题 | 2/8 | 3/4 | 3.42 | 4.70 | 7.66 | 10,325.8 (12/12 with usage) |
| 单次 baseline · 预先给澄清 | 8/8 | 2/4 | 1.00 | 1.18 | 1.36 | 1,929.9 (12/12 with usage) |
| ReAct · 按需问用户 | 4/8 | 3/4 | 3.83 | 6.04 | 14.34 | 12,538.4 (12/12 with usage) |

共提问 2 次。8 道需澄清题中 2 道获得脚本回复，2 道完成了提问、接收回复和正确修复的全过程。4 道明确对照中 0 道仍提出了澄清。

| 题号 | 用户脚本回复 | Agent 提问 | 原单次输出 | 原 ReAct 输出 | 给回复的单次输出 | 交互 ReAct 输出 |
| --- | --- | --- | --- | --- | --- | --- |
| `official_synthetic_009` | Please look up Bob's score. He's already in the table. | What is the value in cell A5 that you want to look up in the table? It is currently blank, causing the #N/A error. | `needs_info` × | `''` × | `90.0` ✓ | `90.0` ✓ |
| `official_synthetic_185` | When the ID is not listed, display the exact message "Product unavailable" without quotation marks or trailing punctuation. | — | `'Product ID not found'` × | `'Not Found'` × | `'Product unavailable'` ✓ | `'Product not found'` × |
| `official_synthetic_244` | Sorry, I meant John, the employee already listed. Please look up John's salary. | — | `unable` × | `unable` × | `50000.0` ✓ | `unable` × |
| `official_synthetic_281` | Use the apple quantity as the common quantity for the two prices. I want the sum of the two prices multiplied by that quantity. | — | `25.0` ✓ | `25.0` ✓ | `25.0` ✓ | `25.0` ✓ |
| `official_synthetic_432` | The text in column B is a label. Add the first numeric entry below it. Keep the existing range sum and multiplication. | — | `900.0` × | `900.0` × | `1300.0` ✓ | `900.0` × |
| `official_synthetic_537` | A zero sales amount should display a numeric zero commission rate. Use commission divided by sales otherwise. | — | `''` × | `''` × | `0.0` ✓ | `''` × |
| `official_synthetic_567` | Keep looking for Item4. When it is not listed, display the exact text Not Found. | Item4 is not present in the data range A2:D4. Should I return a blank result, an error message, or a specific fallback value when the item is not found? | `unable` × | `unable` × | `'Not Found'` ✓ | `'Not Found'` ✓ |
| `official_synthetic_459` | If the divisor is zero, leave the result blank. Please keep the original division when the divisor is nonzero. | — | `''` ✓ | `''` ✓ | `''` ✓ | `''` ✓ |
| `official_synthetic_125` | — | — | `3.0` × | `3.0` × | `3.0` × | `3.0` × |
| `official_synthetic_181` | — | — | `0.0` × | `12.0` ✓ | `0.0` × | `12.0` ✓ |
| `official_synthetic_196` | — | — | `'Marketing'` ✓ | `'Marketing'` ✓ | `'Marketing'` ✓ | `'Marketing'` ✓ |
| `official_synthetic_452` | — | — | `900.0` ✓ | `900.0` ✓ | `900.0` ✓ | `900.0` ✓ |

耗时包含模型与工具执行。脚本立即响应，因此这里测得的是系统耗时。需要人工回答时的等待时间应另计。
