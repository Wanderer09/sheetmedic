"use strict";

const METHODS = [
  ["react", "ReAct"],
  ["plan", "Replan"],
  ["baseline", "单次 Baseline"],
];

const indexedMinimum = '=MIN(INDEX(Sheet1!$C$1:$C$26,MATCH("Start",Sheet1!$E$1:$E$26,0)):INDEX(Sheet1!$C$1:$C$26,MATCH("End",Sheet1!$E$1:$E$26,0)))';
const repairedMinimum = '=MIN(INDIRECT(ADDRESS(MATCH("Start",Sheet1!$E$1:$E$26,0),3)&":"&ADDRESS(MATCH("End",Sheet1!$E$1:$E$26,0),3)))';
const rejectedCandidate = {
  title: "试算报错",
  description: "验证器拒绝了 INDEX:INDEX 写法，返回 Unsupported function: :INDEX。",
  formula: indexedMinimum,
  state: "failed",
};
const minimumPassed = {
  title: "评分通过 · 879",
  description: "拼接起止地址后用 INDIRECT 读取 C5:C20。重算结果与官方参考一致。",
  formula: repairedMinimum,
  state: "passed",
};
const blankLookup = '=IFNA(VLOOKUP(1003,A2:D3,2,FALSE),"")';
const clarifiedLookup = '=IFNA(VLOOKUP(1003,A2:D3,2,FALSE),"Not Found")';
const directComparison = '=IF(A2>B2,"Greater","Less or Equal")';
const comparisonMismatch = {
  title: "评分失败 · 返回 Greater",
  description: "官方参考要求保留比值判断，并在分母为零时返回 Divide by Zero Error。",
  formula: '=IF(B2<>0,IF(A2/B2>1,"Greater","Less or Equal"),"Divide by Zero Error")',
  state: "failed",
};

const CASES = [
  {
    label: "动态区间取最小值",
    id: "official_seed_014",
    round: 1,
    request: "取 C 列中 Start 到 END 之间的最小值。",
    asset: "sheetmedic-demo.png",
    alt: "工作簿标出 C5:C20、原公式和算出 879 的修复公式",
    start: {
      title: "读取公式 · B30",
      description: "两个 ADDRESS 生成的是地址文字。原公式把文字传给 MIN，结果是 #VALUE!。",
      formula: '=-MIN(ADDRESS(MATCH("Start",Sheet1!$E$1:$E$26,0),3),ADDRESS(MATCH("End",Sheet1!$E$1:$E$26,0),3))',
    },
    runs: {
      react: [
        rejectedCandidate,
        { title: "根据反馈换写法", description: '将 "$C$5" 和 "$C$20" 拼成区域地址，再通过 INDIRECT 引用。', formula: repairedMinimum },
        minimumPassed,
      ],
      plan: [
        { title: "制定计划", description: "找到标记行，构造 C 列区间，并检查区间最小值。" },
        rejectedCandidate,
        { title: "调整计划", description: "公式验证失败后，Replan 记录新方案，用 INDIRECT 试算拼接后的区间。" },
        minimumPassed,
      ],
      baseline: [
        { title: "单次生成候选", description: "用 INDEX 分别引用两端，再用冒号构造区间。", formula: indexedMinimum },
        { ...rejectedCandidate, title: "评分失败 · 公式被拒绝", formula: undefined },
      ],
    },
  },
  {
    label: "按员工 ID 查姓名",
    id: "official_synthetic_563",
    round: 2,
    request: "查员工 ID 1003 的姓名，并处理查不到时的结果。",
    asset: "sheetmedic-case-clarification.png",
    alt: "员工 ID 不在查找表中，对比原公式、留空公式和返回 Not Found 的公式",
    start: {
      title: "读取公式 · F5",
      description: "名单中只有 ID 1001 和 1002。VLOOKUP 对 1003 做精确匹配，返回 #N/A。",
      formula: '=VLOOKUP(1003, A2:D3, 2, FALSE)',
    },
    runs: {
      react: [
        { title: "向用户澄清", description: "找不到员工 ID 时，应该留空还是显示一条提示？" },
        { title: "收到模拟用户回复", description: "找不到目标 ID 时，请显示 Not Found。" },
        { title: "评分通过 · Not Found", description: "保留精确匹配，仅在查不到时显示用户指定的内容。", formula: clarifiedLookup, state: "passed" },
      ],
      plan: [
        { title: "制定计划", description: "确认精确匹配列，并检查找不到 ID 时的输出。" },
        { title: "调整计划并试算", description: "Replan 决定用 IFNA 留空，试算得到符合自身预测的空白。", formula: blankLookup },
        { title: "评分失败 · 空白", description: "官方参考要求缺失 ID 返回 Not Found。", state: "failed" },
      ],
      baseline: [
        { title: "单次生成候选", description: "把缺失 ID 的结果留空。", formula: '=IFNA(VLOOKUP(1003,Sheet1!A2:D3,2,FALSE),"")' },
        { title: "评分失败 · 空白", description: "官方参考要求缺失 ID 返回 Not Found。", state: "failed" },
      ],
    },
  },
  {
    label: "自测通过却答错",
    id: "official_synthetic_403",
    round: 1,
    request: "比较 A、B 两列的值，并修正除零错误。",
    asset: "sheetmedic-case-failure.png",
    alt: "三组都返回 Greater，官方参考公式要求报告除零错误",
    start: {
      title: "读取公式 · D5",
      description: "A2 为 10，B2 为 0。原公式判断 A2/B2 是否大于 1，结果是 #DIV/0!。",
      formula: '=IF(A2/B2>1, "Greater", "Less or Equal")',
    },
    runs: {
      react: [
        { title: "试算 · Greater", description: "改成直接比较 A2 和 B2。试算结果与模型自身预测一致。", formula: directComparison },
        comparisonMismatch,
      ],
      plan: [
        { title: "制定计划并试算", description: "用 A2>B2 代替除法，试算得到 Greater。", formula: directComparison },
        { title: "更换输入再试", description: "测试了两组负数，验证的是直接比较的逻辑。分母为零的输出规则仍未确认。" },
        comparisonMismatch,
      ],
      baseline: [
        { title: "单次生成候选", description: "直接比较 A2 和 B2，执行后得到 Greater。", formula: '=IF(Sheet1!A2>Sheet1!B2,"Greater","Less or Equal")' },
        comparisonMismatch,
      ],
    },
  },
];
