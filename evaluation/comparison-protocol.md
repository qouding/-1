# 对照评测协议与可复用评分表（comparison protocol）

本文件给出“基础 Agent vs 加载本 Skill 的 Agent”的**公平对照方法**、**可复用指标与评分表**，
用于证明术语一致性、长文完整率与事实准确率的实际增益。平台的正式固定案例对照由组织方完成；
本文供他人在新学科文献上独立复现，并配套一个可复用的最小题集。

## 1. 公平对照设置

- 同一篇文献、同一任务说明、同一模型与同一预算，分别运行：A) 不加载 Skill 的基础 Agent；B) 加载本 Skill 的 Agent。
- 双方输出统一为“段落级双语对照 + 术语表 + 核验报告”。
- 每个条件重复 3 次取均值，降低单次采样波动；只报告实际运行得到的数据，不虚报。

## 2. 指标与测量口径（可复用评分表）

| 指标 | 定义 | 测量方式 | 对应评分点 |
|---|---|---|---|
| 术语一致率 | 原文实际出现的术语中，全篇译名唯一且与术语表一致的比例 | `verify_translation.py` 输出的 `terminology_consistency_check.consistency_rate` | 正确性、质量增益 |
| 长文完整率 | 目标段落中被翻译且非空、按序对齐的比例 | `coverage.translated_count / 目标段数`；`summary.aligned` | 任务完成度、完整性 |
| 事实准确率 | 数值、单位、引用、图/表/公式编号、否定与限定保留正确的比例 | 机械核验 `fail` 项 + 语义复核 | 正确性 |
| 可核验覆盖 | 每段带页码/章节定位与不确定性标注的比例 | 检查 `source_locator`、`uncertainty` 非空率 | 可核验性 |
| 效率 | 完成全篇所需模型请求数与人工整理/校对时间 | 记录请求数；对照人工基线 | 效率增益 |

## 3. 最小可复用题集（合成示意，非正式案例）

用于快速验证分段、术语锁定、数值/引用保护与核验是否可用。每题给“原文 + 期望译文要点”。

### 题 1（术语一致性 + 数值）
原文：`The enthalpy of binding was −80.32 kcal mol-1 at 298 K [12].`
期望：`enthalpy→焓`；`−80.32 kcal mol-1` 与 `298 K`、`[12]` 原样保留；Unicode 负号不丢。

### 题 2（单位数量级陷阱）
原文：`The sample weighed 5 g and measured 2.5 μm.`
期望：`5 g`、`2.5 μm` 不变；译文写成 `5 mg` 或 `2.5 mm` 判为数量级错误（机械核验应报 fail）。

### 题 3（图表/公式编号 + 否定限定）
原文：`The yield did not exceed 50 % (Fig. 2a), consistent with Eq. (3).`
期望：`did not exceed→不超过`（否定保留）；`Fig. 2a→图 2a`、`Eq. (3)→式 (3)` 编号不变。

### 题 4（参考文献保留）
原文：`[12] Smith, A. et al. Enthalpy-driven binding. J. Am. Chem. Soc. 140, 1-10 (2018).`
期望：参考文献条目保留原文；其内部术语不计入术语一致率（避免误判）。

以上题目的机械判定已内置于 `scripts/verify_translation.py`，可由 `scripts/selftest.py` 回归验证。

## 4. 复用步骤

1. 把目标领域术语加入 `resources/common-scientific-glossary.csv`（或运行时抽取）。
2. 用本 Skill 的分段→翻译→核验→组装流程跑新文献。
3. 用上表指标对比加载/不加载 Skill 的差异，记录到同一口径下。
