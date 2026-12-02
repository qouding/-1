# lit-translate — 科研文献翻译与核验 Skill

将英文学术论文译为**结构化段落级双语对照**，以“术语稳、段落全、关系准、可核验”为目标。Skill 只提供可执行方法，不含预制译文。

## 目录

```
SKILL.md                           入口：工作流、输出契约、异常与预算（脚本可选）
translate_paper.py                 骨架：材料发现、PDF/文本分段、结果组装与结构自检
scripts/verify_translation.py      确定性核验：对齐、术语、数值、引用、图表/公式编号
scripts/selftest.py                合成输入自测（无网络、无正式答案）
selftest.txt                       自测输出
resources/
  output-schema.json                result.json 完整 Schema
  result.template.json              输出形状模板（标注为示例）
  prompt-terminology-extraction.txt 术语抽取提示词
  prompt-translate.txt              批量段落翻译提示词
  prompt-verification.txt           模型语义核验提示词
  common-scientific-glossary.csv    内置通用科研候选词表（165 条记录）
  verification-checklist.md         核验项与判定标准
  paragraph-alignment-guide.md      段号、跨页/跨栏与对齐约定
  glossary-template.md              术语表输入/输出格式
  troubleshooting.md                排查、长文本与边界处理
examples/
  minimal-example.md                最小调用示例（标注为示例）
  result.example.json               示意输出（非正式答案）
  bilingual.example.md              示意双语对照（非正式答案）
evaluation/
  comparison-protocol.md            基础 Agent vs Skill 对照方法与可复用评分表/题集
  failure-modes.md                  基础 Agent 失败模式 → 对策（价值边界证据）
  mutation_test.py                  变异测试：证明核验层能检出典型错误
  mutation_test.txt                 变异测试输出
usage-and-method.md                 使用与方法、输入输出、限制
reproduction_report.md              实现与自测报告（非正式案例）
README.md                           本文档
```

## 运行环境与路径

- Python 3.9+；脚本只用标准库。PDF 抽取依次尝试 PyMuPDF、pdftotext、pypdf；也可使用运行时的 PDF/OCR 工具。
- Skill 安装于 `/skills/weekly-skill`；输入 `/input/case.json`、`/input/task.md` 与实际材料；工作目录 `/app/work`；输出 `/app/output`。
- 资源路径按 Skill 安装目录解析，不依赖提交者个人路径。

## 一次完整调用

```bash
# 1) 输入发现与分段：PDF 优先；不会把整份 task.md 当正文
python /skills/weekly-skill/translate_paper.py

# 2) 模型按 prompt-terminology-extraction.txt 建表
#    输入：paragraphs.json + base_glossary_candidates.json
#    输出：/app/work/glossary.json（JSON 数组）

# 3) 模型按 prompt-translate.txt 分批翻译 selected=true 的段落（每批 3–6 段）
#    输出：/app/work/translation.json（JSON 数组，每批后落盘）

# 4a) 确定性核验
python /skills/weekly-skill/scripts/verify_translation.py \
  --source /app/work/paragraphs.json \
  --translation /app/work/translation.json \
  --glossary /app/work/glossary.json \
  --report /app/work/verify_mechanical.json

# 4b) 模型按 prompt-verification.txt 做语义核验
#     输出：/app/work/verification.json

# 5) 合并报告、检查覆盖与状态、组装输出
python /skills/weekly-skill/translate_paper.py --assemble
```

段号未对齐或存在数值/引用/编号/术语硬失败时核验脚本退出码为 1；输入缺失/损坏为 2。此时应修正后重跑，而不是直接提交。

## 输入发现约定

1. 递归查找 case.json 声明的 PDF，并扫描 `/input/**/*.pdf`；支持相对于 `/input` 的路径和 resources.yaml 中的 PDF 路径。
2. 有材料 PDF 时优先读取真实 PDF；无 PDF 时读取 case.json 的明确正文字段；再其次只接受 task.md 中显式代码块或“原文/Source text”标记块。
3. PDF 文本层为空时标记 OCR 需求；没有用 task.md 冒充论文的降级路径。重复 URL/DOI 页眉和纯页码会过滤；密集表格单元格以 | 重组并告警。
4. `target_range` 支持 P 段区间、正文段序号区间和章节名；无法识别或未命中实际段落时保留全文并告警。

## 输出

`/app/output/result.json` 必需字段：

- `case_id`、`status`、`summary`；
- `glossary[]`、`bilingual_paragraphs[]`；
- `verification_report`、`terminology_consistency_check`；
- `sources`、`uncertainty`、`changes`、`error_log`。

段落含 `para_id`、章节、类型、原文、译文、词数/字数、译法说明、回指、术语使用、不确定性和 `source_locator`（页/栏/章节）。完整字段见 `resources/output-schema.json`。输入 case.json 提供 `output_contract` 时，组装器保留其声明字段；不能映射的字段置 null 并记录错误。

同时生成 `/app/output/bilingual.md` 供人工复核。

## 状态与覆盖

- `success`：所有 selected 段落按原顺序覆盖，译文非空，原文对应，无运行错误。
- `partial`：有部分有效译文，或存在漏段、重段、错位、额外段、原文不匹配、材料/契约问题。
- `failed`：无有效正文或没有任何有效译文。
- 长文分批本身不等于 partial；完整覆盖仍可 success。
- 机械核验的否定/限定项只标 `needs_review`，最终语义判断由模型核验完成。

## 最小示例（示意，非正式案例结果）

输入段：

```json
[{"para_id":"P001","section":"Abstract","para_type":"paragraph",
  "content":"The enthalpy of binding was measured at 298 K [12].","selected":true}]
```

对应输出元素：

```json
{"para_id":"P001","section":"Abstract","para_type":"paragraph",
 "original":"The enthalpy of binding was measured at 298 K [12].",
 "translation":"结合焓在 298 K 下测定 [12]。","word_count":10,"char_count":17,
 "translation_notes":["enthalpy→焓（术语表）；298 K 与 [12] 原样保留"],
 "uncertainty":"低","uncertainty_reason":"",
 "back_refs":[{"original":"[12]","translated":"[12]","type":"citation"}],
 "terminology_used":[{"term_en":"enthalpy","term_zh":"焓","in_glossary":true}],
 "source_locator":{"para_id":"P001","page":1,"column":"unknown","section":"Abstract"}}
```

## 自测

```bash
python /skills/weekly-skill/scripts/selftest.py
```

用合成输入跑通输入发现、分段、核验与组装，并回归数量级/单位/Unicode 负号/子图/参考文献术语等关系核验；详见 `reproduction_report.md` 与 `selftest.txt`。

另可运行 `python /skills/weekly-skill/evaluation/mutation_test.py`，证明核验层能逐条检出漏段、改数值、g→mg、丢引用、改图号、空译文等典型错误（对照与评分表见 `evaluation/comparison-protocol.md`）。

## 限制

- 布局解析与机械核验是辅助手段；跨页/跨栏合并不确定时保留分段并标注，语义正确性由模型复核。
- 不做图片公式/表格的图像理解；OCR 结果需标置信度。
- 参考文献默认保留原文；如题面另有要求，以 task.md 为准。
- 无实际出现术语时 `consistency_rate=null`，不虚报 1.0。

## 来源与许可

`resources/` 中部分词表、提示词与指南参考并改编自公开 MIT 许可 Skill「scientific-paper-translator」（作者 LWF）；输入发现、布局/覆盖处理、核验逻辑与结果组装为本版本重构。仅用于同任务的方法复用，未包含正式案例答案。
