# 基础 Agent 的典型失败模式与本 Skill 的对策（价值边界证据）

本文件从“朴素翻译（基础 Agent）易犯的错误”出发，逐条说明本 Skill 的对应能力与可运行证据，
用于说明新增能力相对已有翻译方案的价值边界。

| # | 基础 Agent 典型失败模式 | 本 Skill 的对策 | 可运行证据 |
|---|---|---|---|
| 1 | 长文一次性塞入导致截断/漏段；跨页跨栏段落错位或重复 | 确定性分段 + 稳定段号（P/H/T/A/K/C/F/R）+ 分批翻译 + 覆盖检查 | `translate_paper.py`、`scripts/selftest.py` |
| 2 | 同一术语在标题/摘要/正文/图注译名不一致 | 术语表全篇锁定唯一 `term_zh`，机械核验按 term 聚合不一致位置 | `verify_translation.py` 的 `terminology_consistency_check` |
| 3 | 数值、单位、百分比、科学计数法被改 | 数值多重集核对（含前导小数 `.05`）+ 单位语义/数量级检查（g→mg、kcal 被删报 fail） | `evaluation/mutation_test.py`（改数值/数量级/删单位用例） |
| 4 | 引用 [n]/(Author, year)、图/表/公式编号丢失、错号或顺序颠倒 | 引用与编号专门解析器逐条比对 + 顺序核对，子图字母与范围保留 | `scripts/selftest.py`（引用顺序用例）、`mutation_test.py`（丢引用/改图号用例） |
| 5 | 否定、双重否定、限定、因果方向译反 | 语义核验 + 机械定位 `needs_review`，禁止为通顺改变因果方向 | `resources/prompt-verification.txt` |
| 6 | 译文无法指回原文、译不准处被含混处理 | 每段带 `source_locator`（页/栏/章节）+ `uncertainty` + `human_review_list` | `result.template.json`、`examples/result.example.json` |
| 7 | 公式/参考文献被误译破坏 | 公式本体与参考文献条目按规则保留原文（仅译说明文字）；编号/数值变化由机械层抓住，正文整体保留由语义核验确认 | `resources/prompt-translate.txt` 规则 5、`verify_translation.py` 编号/数值检查 |

## 结论

本 Skill 的新增能力不是“写一条更长的提示词”，而是**确定性、可复用的核验层**：
它能在译文产出后，机械地抓住上表第 1–4 类错误（含前导小数、单位、引用与编号顺序），并把第 5–7 类的语义与正文保留风险显式标记出来交由模型复核与人工确认。
`evaluation/mutation_test.py` 用“往正确译文注入错误、确认每条都被检出”的方式证明该层真实有效，而非文字自述。
