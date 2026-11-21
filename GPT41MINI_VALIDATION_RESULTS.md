# SheetMedic 96 题模型对照

本轮用 `gpt-4.1-mini-2025-04-14` 跑同策略单次 baseline 与 ReAct，共核验 192 条记录。题目、候选修复策略、原评分器、LibreOffice 和每题预算与 GPT-6.1 Sol 的保存结果一致。GPT-4.1 mini 沿用旧实验的 Chat Completions 接口与 temperature 0.2，GPT-6.1 Sol 使用 Responses 接口。

| 模型 | 方案 | 准确率 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| GPT-4.1 mini | 单次 baseline | 73/96 (76.0%) | 1.00 | 1.29 | 2.98 | 1,914.3 (96/96 with usage) |
| GPT-4.1 mini | ReAct | 67/96 (69.8%) | 3.56 | 5.03 | 11.06 | 11,016.3 (96/96 with usage) |
| GPT-6.1 Sol | 单次 baseline | 73/96 (76.0%) | 1.00 | 2.38 | 4.08 | 1,906.2 (96/96 with usage) |
| GPT-6.1 Sol | ReAct | 73/96 (76.0%) | 2.50 | 6.75 | 11.89 | 7,210.6 (96/96 with usage) |

耗时包含模型请求、工具调用与提交公式时的重算。tokens 为每题所有请求的输入加输出。本轮两种方案合计运行 107.1 秒。

## 逐题配对

| 模型 | 都通过 | 仅 ReAct 通过 | 仅 baseline 通过 | 都失败 |
| --- | ---: | ---: | ---: | ---: |
| GPT-4.1 mini | 64 | 3 | 9 | 20 |
| GPT-6.1 Sol | 73 | 0 | 0 | 23 |

GPT-4.1 mini 仅 baseline 通过的题目为 `official_synthetic_489`, `official_synthetic_566`, `official_synthetic_189`, `official_synthetic_273`, `official_synthetic_606`, `official_synthetic_356`, `official_synthetic_362`, `official_synthetic_617`, `official_synthetic_020`。

## 仅 ReAct 通过的题目

| 题目 | baseline 输出 | ReAct 输出 | 轨迹观察 |
| --- | --- | --- | --- |
| `official_synthetic_280` | `0.0` | `12.0` | 首个候选通过，工具用于确认 |
| `official_synthetic_181` | `0.0` | `12.0` | 首个候选通过，工具用于确认 |
| `official_synthetic_283` | `4700.0` | `1500.0` | 首个候选通过，工具用于确认 |

按工具调用的先后顺序判断。错误反馈发生在修改候选之前，能提供直接的纠错证据。首个候选通过时，日志可以证明工具确认了结果，单凭这条轨迹难以确定少掉工具后模型是否仍会给出同一个公式。

### 有试算反馈后再修改候选的轨迹

全部成功题中有 11 道留下了这类轨迹。其中 11 道的单次 baseline 也通过。换了公式写法有时仍是同一个计算，优先看实际返回值发生变化的例子。

- `official_synthetic_282` 第 5 轮调用 `test_formula`。候选 `=SUM(B2:B4)+AVERAGE(C2:C4)&"text"` 得到 `'700text'`。第 7 轮改用 `=(SUM(B2:B4))+(AVERAGE(C2:C4))+IFERROR(("text")+0,0)`，最后通过原评分器。
- `official_synthetic_430` 第 1 轮调用 `test_formula`。候选 `=SUM(B2*C2, B3*C3, "abc")` 得到 `#VALUE!`。第 5 轮改用 `=SUM(B2*C2, B3*C3)`，最后通过原评分器。
- `official_synthetic_555` 第 1 轮调用 `test_formula`。候选 `=SUM(B2*C2, B3*C3, "Text")` 得到 `#VALUE!`。第 5 轮改用 `=SUM(B2*C2, B3*C3)`，最后通过原评分器。
- `official_synthetic_000` 第 1 轮调用 `test_formula`。候选 `=B2*C2 + "abc"` 得到 `#VALUE!`。第 3 轮改用 `=B2*C2`，最后通过原评分器。

### 工具统计

`inspect_calculation` 8 次、`inspect_range` 23 次、`probe_formula` 41 次、`read_range` 6 次、`test_formula` 149 次。
全部 ReAct 成功题的轨迹分类为 首个候选通过，工具用于确认 48 题、试算或反例失败后换公式 10 题、先读取证据再试算 7 题、改掉了参考不符的候选 1 题、采用分项诊断给出的候选 1 题。

## 本轮结论

GPT-4.1 mini 的 ReAct 相比其单次 baseline 净少通过 6 题，准确率低 6.25 个百分点。平均每题耗时约为单次 baseline 的 3.9 倍，tokens 为 5.8 倍。GPT-6.1 Sol 的两条路径在这批题上通过的是相同的 73 道题。

三道 ReAct 独有成功题都涉及单件总价。在 synthetic 280 和 181，ReAct 沿用原式指向第 2 行的计算，提交 `=B2*C2`。单次 baseline 按目标单元格所在的第 6 行取数，得到 0。在 synthetic 283，ReAct 修复了原式中第 2 行的单件计算，得到 1500。单次 baseline 改成整段合计，得到 4700。ReAct 在第 1 轮就提出了正确候选，其中 synthetic 283 的区域读取和试算也由同一轮发出。

工具有局部用处。例如 synthetic 282 的分项诊断让模型从文本 `700text` 转为数值 `700`。工具循环也引入了失败：synthetic 606 已试算出正确的 0，随后反例参数无法解析为 JSON，agent 中止；synthetic 489 先试算出正确的 50，后续换成把文本引用当零的候选，提交了 30。另有四道找不到查找项的题，单次 baseline 加上无匹配处理，ReAct 选择结束并报告缺少数据。
