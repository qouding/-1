---
name: lit-translate
description: >
  科研文献双语翻译与核验技能。把英文学术论文翻译为中文，产出结构化双语对照结果：
  段落级对齐、锁定术语表、逐项核验报告与可回到原文的证据。重点保证术语一致、段落
  完整、关系准确、译文可核验。触发条件：文献翻译、翻译论文/文献、科研阅读、论文
  英译中、双语对照翻译、bilingual translation、translate this paper、translate
  the following passage/paper、把这篇文献翻译成中文。
---

# 科研文献翻译与核验（lit-translate）

把真实科研文献译成**段落级结构化双语对照**，而不是大意或改写。四个目标：

- **术语稳**：术语表全篇锁定唯一译名，标题、摘要、正文、图注、结论一致。
- **段落全**：按语义边界分段并给稳定段号（正文 P、标题 H、题名 T、摘要 A、关键词 K、图注/表注 C、公式 F、参考文献 R），逐段对齐，不漏、不重、不错位。
- **关系准**：数字与单位、公式与图表编号、文献引用、否定与限定条件与原文一致。
- **可核验**：每段带页码/章节定位、译法依据和不确定性；译不准处显式标注，不写成事实。

本技能是方法，不含任何预制正式译文。`result.template.json` 与 `examples/` 是模板和示例，不是正式案例答案。

## 核心原则（优先级从高到低）

1. **先覆盖、后润色**：预算内优先保证“所有目标段落都有译文”，其次才逐项核验。宁可给诚实的 partial 并注明缺失段号，也不要中途停止。
2. **读真实材料**：PDF 是事实依据；不依据文件名或领域标签臆造内容。
3. **数值与引用零改动**：数值、单位、`[n]`/`(Author, year)`、图/表/公式编号原样保留；公式本体与参考文献条目保留原文。
4. **不确定即标注**：不确定译法标 `uncertainty=中/高` 并写原因，写进 `human_review_list`。

## 工作流（模型主导；脚本是可选的确定性助手）

### 步骤 1 — 抽取正文并分段

优先运行：

```bash
python /skills/weekly-skill/translate_paper.py
```

它读 `/input/case.json`、`/input/task.md` 与 `/input` 中的材料 PDF，写 `/app/work/paragraphs.json`（含 `paragraphs[]`、`source`、`target_range`、`warnings`、`errors`）和 `/app/work/base_glossary_candidates.json`。

- 存在材料 PDF 时优先解析 PDF；`task.md` 只取显式“原文/Source text”块，绝不把题面当论文。
- 保留页码/栏；过滤重复页眉页码；密集表格页的连续短单元格用 `|` 合并并告警。
- 若脚本不可用或失败，改用运行时 `pdf-text-tool`/OCR 读 PDF，按空行、章节标题、图注、公式、参考文献条目边界自行分段，并给每段稳定 `para_id` 与 `page/column/section`。
- 抽查若干段确认与原文页面对应。

### 步骤 2 — 建术语表并锁定

- 参考 `/app/work/base_glossary_candidates.json`（只含原文实际出现的内置候选）。
- 按 `resources/prompt-terminology-extraction.txt` 抽取本文术语并确定译名，写 `/app/work/glossary.json`（**JSON 数组**）。
- 同一术语全篇只用一个 `term_zh`；后续批次不得改译名。

### 步骤 3 — 分批逐段翻译

- 按 `resources/prompt-translate.txt`，每批 3–6 段，携带完整术语表和前一批末尾两段上下文；只翻译 `selected=true` 的段落。
- 每批合并进 `/app/work/translation.json`（**JSON 数组**）并立即落盘。
- 每段输出：`para_id/section/para_type/original/translation/translation_notes/uncertainty/uncertainty_reason/back_refs/terminology_used`；`original` 逐字等于源段。

### 步骤 4 — 核验

- 先由模型按 `resources/prompt-verification.txt` 逐项核验（段落对齐、数字单位、公式/图表/引用编号、否定限定、术语一致），写 `/app/work/verification.json`。
- 再运行机械核验（**免费且确定性**，逐项列出数值/单位/引用/图/表/公式编号证据；脚本不可用时由模型逐项核验代替，非零退出说明存在硬错误，优先修正但不阻断输出）：

```bash
python /skills/weekly-skill/scripts/verify_translation.py \
  --source /app/work/paragraphs.json \
  --translation /app/work/translation.json \
  --glossary /app/work/glossary.json \
  --report /app/work/verify_mechanical.json
```

- 修正能修正的问题；无法确定的写 `human_review_list`。

### 步骤 5 — 组装输出

```bash
python /skills/weekly-skill/translate_paper.py --assemble
```

写 `/app/output/result.json` 和 `/app/output/bilingual.md`。若脚本不可用，直接按 `resources/result.template.json` 写 `result.json`（字段与 `resources/output-schema.json` 一致）。

组装器会归一化形状、补齐段落定位、合并两份核验、按覆盖判定状态；**缺少核验文件不会导致译文覆盖被判为 partial**，只会写入 error_log 提示。

## result.json 契约

- 顶层必填：`case_id`、`status`、`summary`、`glossary[]`、`bilingual_paragraphs[]`、`verification_report`、`terminology_consistency_check`、`sources`、`uncertainty`、`changes`、`error_log`。
- `status`：所有目标段按序覆盖、译文非空、无重复/缺失/错位/原文不一致、无硬核验失败时为 `success`；有部分有效结果或数据缺口为 `partial`；无正文或无译文为 `failed`。
- `bilingual_paragraphs[]`：`para_id/section/para_type/original/translation/word_count/char_count/translation_notes/uncertainty(低|中|高)/uncertainty_reason/back_refs/terminology_used/source_locator`。
- **完整性硬门槛**：`bilingual_paragraphs[]` 必须覆盖全部 `selected=true` 段，`original` 必须逐字回显源段（**不得省略原文**，否则译文无法核验），`summary.total_paragraphs` 与 `translated_paragraphs` 等于目标段数；`bilingual.md` 必须逐段列出原文与译文。任何缺段都要在 `coverage.missing`/`error_log` 明确列段号，不得静默跳过。
- **证据必须逐项带定位**：`verification_report` 的每个条目都要带 `para_id` 与原文/译文片段；数字、单位、引用、图/表/公式编号要**逐条列出**（pass/fail/warn），不得只写“已检查”。
- `terminology_consistency_check`：只统计原文实际出现的术语；无此类术语时 `consistency_rate=null`。
- 完整定义见 `resources/output-schema.json`，示例形状见 `resources/result.template.json`（标注为示例）。

## 异常与边界

| 情况 | 处理 | 建议 status |
|---|---|---|
| PDF 无文本层 | 用 OCR；无 OCR 则写清失败原因 | partial/failed |
| 中英混杂 | 只译可判断部分，其余保留并标注 | partial |
| 短文本 | 正常翻译，可少建术语表 | success |
| 长文分批 | 分批不是错误；全覆盖仍可 success | success/partial 按覆盖 |
| 公式/表格为图片 | 保留对象并标注未译部分 | partial |
| 参考文献无法解析 | 保留原文，标注 `ref_unparsed` | partial |
| 术语不确定 | 保留原文或试译，confidence=low，写原因 | success/partial 按覆盖 |
| 原文残缺 | 标注范围，只译可判断部分 | partial |

## 预算管理（64 请求 / 900 秒 / 每次 ≤16384 token）

- 先跑确定性脚本；模型请求留给术语、翻译、语义核验。
- 按段落 token 估算批量（通常 3–6 段），预先估算 `ceil(段数/批量)+术语批次+核验批次` 是否低于预算。
- 术语与核验也按章节分批，禁止整篇长文和全部译文一次性塞进单次请求。
- 每批立即落盘；接近预算时先保存完整的 partial 并写清已覆盖段号与缺失段号，不伪造剩余译文。

## 复用与自查

- 术语表、分段规则、核验口径与评分表可复用于新学科文献；对照方法与可复用题集见 `evaluation/comparison-protocol.md`，失败模式与对策见 `evaluation/failure-modes.md`。
- 功能回归：`python /skills/weekly-skill/scripts/selftest.py`；核验价值证据：`python /skills/weekly-skill/evaluation/mutation_test.py`。
