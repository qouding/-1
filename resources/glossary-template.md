# 术语表格式

运行时的唯一中间格式是 `/app/work/glossary.json` 的 **JSON 数组**。每个术语字段如下：

```json
{
  "term_en": "attention mechanism",
  "term_zh": "注意力机制",
  "category": "方法/模型",
  "abbreviation": null,
  "occurrences": 3,
  "first_seen": "P002",
  "source": "auto_extract",
  "confidence": "high",
  "translation_basis": "标准译法",
  "notes": ""
}
```

- `occurrences` 按实际原文计数，`first_seen` 为真实首次段号。
- `source`：auto_extract / user_provided / verified。
- `confidence`：high / medium / low。
- 同一术语全篇只锁定一个 `term_zh`；多义词按语境拆条并写判别条件。

用户可以提供 CSV 或 Markdown 术语表，但使用前必须转换为上述 JSON 数组。CSV 表头建议为 `term_en,term_zh,category,abbreviation,notes`；其余字段由实际文献补齐。

内置 `common-scientific-glossary.csv` 只是候选词表；先筛出原文实际出现的术语，再由模型确认，不得把整份词表当作本文术语表。
