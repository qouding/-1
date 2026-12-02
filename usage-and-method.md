# 使用与方法说明（usage-and-method）

## 适用场景

把一篇真实科研论文（或其明确段落区间）从英文译为中文，输出段落级双语对照、术语表、核验报告与可回到原文的证据。聚焦四个问题：术语稳、段落全、关系准、可核验。

## 调用方式

1. 触发词见 `SKILL.md` frontmatter（文献翻译 / translate this paper / 把这篇文献翻译成中文 等）。
2. 运行时读取 `/input/case.json`、`/input/task.md` 与实际 PDF。
3. 按 `SKILL.md` 五步执行；脚本路径为 `/skills/weekly-skill/`。

## 关键方法

- **输入发现**：`translate_paper.py` 递归读取正文字段、扫描并优先解析 PDF，绝不把题面当论文；保留页码/栏。
- **布局分段**：空行与章节/图注/公式/参考文献边界切分，过滤页眉页码，密集表格单元格以 `|` 合并；续段仅在明确语义接续时合并。
- **术语锁定**：内置 165 条通用候选词表 + 模型抽取，同一源术语全篇一个 `term_zh`。
- **分批翻译**：每批 3–6 段，携带术语表与前两段上下文，逐段输出段落对象。
- **双重核验**：模型语义核验 + `verify_translation.py` 机械核验（段号对齐、数值多重集、引用/图表/公式编号、术语一致率）。
- **组装**：`translate_paper.py --assemble` 归一化并写 `result.json` 与 `bilingual.md`。

## 输入输出

- 输入：`case.json`（正文字段/材料路径/`target_range`/`output_contract`）、`task.md`、材料 PDF。
- 输出：`/app/output/result.json`（字段见 `resources/output-schema.json`，形状见 `resources/result.template.json`）、`/app/output/bilingual.md`。

## 限制

- 布局解析与机械核验是辅助手段；跨页/跨栏合并不确定时保留分段并标注。
- 图片公式/表格不做图像理解；OCR 结果标置信度。
- 参考文献默认保留原文。
- 无正式测试案例或白板；`examples/` 仅为示意示例。

## 自查

- 功能回归：`python scripts/selftest.py`（分段、核验、组装）。
- 核验价值证据：`python evaluation/mutation_test.py`（注入典型错误并确认被检出）。
- 对照方法与评分表：`evaluation/comparison-protocol.md`、`evaluation/failure-modes.md`。
- 详见 `reproduction_report.md`。
