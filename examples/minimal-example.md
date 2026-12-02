# 最小调用示例（示例，非正式案例答案）

以下是一段**示意性**英文摘要及其调用方式；正式运行时原文来自 `/input/case.json` 与材料 PDF。

## 输入

`/input/case.json`：

```json
{
  "case_id": "demo-case",
  "source_text": "The enthalpy of binding was measured at 298 K [12]. The metal ion affinity of Na+ was -80.32 kcal mol-1."
}
```

`/input/task.md`：

```markdown
把这篇文献翻译成中文，保留数值、单位和引用编号。
```

## 调用

```bash
python /skills/weekly-skill/translate_paper.py           # 输入发现 + 分段
# 模型按 SKILL.md 步骤 2–4 抽取术语、逐段翻译、核验
python /skills/weekly-skill/translate_paper.py --assemble # 写 result.json 与 bilingual.md
```

## 示意输出（标注为示例）

见同目录 `result.example.json` 与 `bilingual.example.md`。核心结构：

```json
{
  "status": "success",
  "summary": {"total_paragraphs": 2, "translated_paragraphs": 2},
  "bilingual_paragraphs": [
    {"para_id": "P001", "original": "The enthalpy of binding was measured at 298 K [12].",
     "translation": "结合焓在 298 K 下测定 [12]。", "source_locator": {"page": 1}}
  ]
}
```

**说明**：本示例为演示接口与字段结构，不代表任何正式测评案例。
