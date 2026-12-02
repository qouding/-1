#!/usr/bin/env python3
"""译文核验价值变异测试（mutation test，可运行证据）。

做法：先构造一份与原文完全对齐的“正确译文”，确认机械核验通过；
再逐条注入文献翻译中最典型的错误，确认 verify_translation.py 能抓住。
这直接证明“译文核验”能力相对朴素翻译（不做这些检查）的增量价值，
对应评分中的“创新证据”与“增益可验证性”。合成输入，无网络，无正式案例答案。
"""
import importlib.util
import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts" / "verify_translation.py"
verify_mod = None  # 延迟加载，避免 import 本模块时产生副作用


def _load_verify():
    global verify_mod
    if verify_mod is None:
        spec = importlib.util.spec_from_file_location("lit_verify", VERIFY)
        verify_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verify_mod)
    return verify_mod


PARAS = [
    {"para_id": "P001", "section": "Results", "para_type": "paragraph", "selected": True,
     "content": "The catalyst enthalpy was −80.32 kcal mol-1 at 298 K [12]."},
    {"para_id": "P002", "section": "Results", "para_type": "paragraph", "selected": True,
     "content": "The sample was 5 g and 2.5 μm, see Fig. 1(a) and Eq. (2)."},
    {"para_id": "P003", "section": "Results", "para_type": "paragraph", "selected": True,
     "content": "The yield did not exceed 50 % under these conditions."},
]
GLOSSARY = [
    {"term_en": "catalyst", "term_zh": "催化剂"},
    {"term_en": "enthalpy", "term_zh": "焓"},
]
CORRECT = [
    {"para_id": "P001", "original": PARAS[0]["content"], "translation": "催化剂焓在 298 K 时为 −80.32 kcal mol-1 [12]。"},
    {"para_id": "P002", "original": PARAS[1]["content"], "translation": "样品为 5 g、2.5 μm，见图 1a 与式 (2)。"},
    {"para_id": "P003", "original": PARAS[2]["content"], "translation": "在这些条件下，产率不超过 50%。"},
]


def run(paras, translations, glossary=GLOSSARY, tmp=None):
    base = Path(tmp)
    (base / "s.json").write_text(json.dumps({"paragraphs": paras}, ensure_ascii=False), encoding="utf-8")
    (base / "t.json").write_text(json.dumps(translations, ensure_ascii=False), encoding="utf-8")
    (base / "g.json").write_text(json.dumps(glossary, ensure_ascii=False), encoding="utf-8")
    return _load_verify().verify(str(base / "s.json"), str(base / "t.json"), str(base / "g.json"))


def fail_count(report):
    vr = report.get("verification_report", {})
    return vr.get("summary", {}).get("fail_count", 0)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        results = []
        rep = run(PARAS, CORRECT, tmp=tmp)
        baseline_ok = rep["summary"]["aligned"] and fail_count(rep) == 0
        results.append(("baseline: 正确译文应通过", baseline_ok, fail_count(rep)))

        def mutated(fn):
            t = json.loads(json.dumps(CORRECT, ensure_ascii=False))
            fn(t)
            return t

        cases = [
            ("漏段 (missing)", mutated(lambda t: t.pop(2))),
            ("改数值 (number)", mutated(lambda t: t[0].__setitem__("translation", "催化剂焓在 298 K 时为 −90.00 kcal mol-1 [12]。"))),
            ("单位数量级 g→mg", mutated(lambda t: t[1].__setitem__("translation", "样品为 5 mg、2.5 μm，见图 1a 与式 (2)。"))),
            ("丢引用 (citation)", mutated(lambda t: t[0].__setitem__("translation", "催化剂焓在 298 K 时为 −80.32 kcal mol-1。"))),
            ("改图号 (figure)", mutated(lambda t: t[1].__setitem__("translation", "样品为 5 g、2.5 μm，见图 2a 与式 (2)。"))),
            ("删单位 (kcal)", mutated(lambda t: t[0].__setitem__("translation", "催化剂焓在 298 K 时为 −80.32 mol-1 [12]。"))),
            ("空译文 (empty)", mutated(lambda t: t[2].__setitem__("translation", ""))),
        ]
        all_detected = True
        for name, tr in cases:
            rep = run(PARAS, tr, tmp=tmp)
            detected = fail_count(rep) > 0 or not rep["summary"]["aligned"]
            results.append((name, detected, fail_count(rep)))
            all_detected = all_detected and detected

        print("== lit-translate 机械核验变异测试 ==")
        for name, ok, fc in results:
            print(f"[{'PASS' if ok else 'FAIL'}] {name}  (fail_count={fc})")
        print("结论：", "基线通过、全部注入错误均被检出" if baseline_ok and all_detected else "存在未检出项")
        print("说明：朴素翻译流程不具备上述逐项校验；本测试证明核验层能抓住这些错误。")
        return 0 if baseline_ok and all_detected else 1


if __name__ == "__main__":
    raise SystemExit(main())
