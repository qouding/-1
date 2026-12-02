#!/usr/bin/env python3
"""lit-translate self-test（合成输入，无网络，无正式案例答案）。

覆盖：输入发现与分段、段落类型、机械核验、组装与结果形状，以及数量级/单位/
Unicode 负号/子图/参考文献术语等关系核验回归。退出码 0 表示通过。
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TP = ROOT / "translate_paper.py"
VERIFY = ROOT / "scripts" / "verify_translation.py"


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(args, env=None):
    return subprocess.run([sys.executable, *[str(a) for a in args]],
                          capture_output=True, text=True, env=env or os.environ)


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


SOURCE = """A Test Paper

Abstract
The catalyst enthalpy was measured at 298 K [12].

Introduction
The sample size was 2.5 μm and the yield was 50 % with 5 mg and 5 mg. See Fig. 1 and Eq. (2).

Figure 1. Test caption at 298 K.

\\begin{equation} \\Delta G = \\Delta H - T\\Delta S \\end{equation}

References
[1] Smith, A. Test reference."""


def test_pipeline():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        inp, work, out = base / "input", base / "work", base / "out"
        inp.mkdir(); work.mkdir(); out.mkdir()
        dump(inp / "case.json", {"case_id": "selftest", "source_text": SOURCE})
        (inp / "task.md").write_text("Translate the paper.", encoding="utf-8")
        env = dict(os.environ, INPUT_DIR=str(inp), WORK_DIR=str(work), OUTPUT_DIR=str(out))
        r = run([TP], env)
        assert r.returncode == 0, r.stderr
        doc = json.loads((work / "paragraphs.json").read_text())
        paras = doc["paragraphs"]
        kinds = {p["para_type"] for p in paras}
        assert paras[0]["para_type"] == "title"
        for need in ("abstract", "caption", "formula", "reference"):
            assert need in kinds, kinds
        tr = []
        for p in paras:
            t = p["content"].replace("catalyst", "催化剂").replace("enthalpy", "焓")
            if p["para_type"] == "title":
                t = "测试论文"
            tr.append({"para_id": p["para_id"], "section": p["section"],
                       "para_type": p["para_type"], "original": p["content"], "translation": t})
        dump(work / "translation.json", tr)
        dump(work / "glossary.json", [
            {"term_en": "catalyst", "term_zh": "催化剂", "category": "物质/材料", "abbreviation": None,
             "occurrences": 1, "first_seen": "A001", "source": "auto_extract", "confidence": "high",
             "translation_basis": "标准译法"},
            {"term_en": "enthalpy", "term_zh": "焓", "category": "物理量/单位", "abbreviation": None,
             "occurrences": 1, "first_seen": "A001", "source": "auto_extract", "confidence": "high",
             "translation_basis": "标准译法"}])
        rv = run([VERIFY, "--source", work / "paragraphs.json", "--translation", work / "translation.json",
                  "--glossary", work / "glossary.json", "--report", work / "verify_mechanical.json"], env)
        assert rv.returncode == 0, rv.stderr
        (work / "verification.json").write_text("{}", encoding="utf-8")
        ra = run([TP, "--assemble"], env)
        assert ra.returncode == 0, ra.stderr
        res = json.loads((out / "result.json").read_text())
        assert res["status"] == "success"
        assert res["summary"]["translated_paragraphs"] == res["summary"]["total_paragraphs"]
        for key in ("case_id", "status", "summary", "glossary", "bilingual_paragraphs",
                    "verification_report", "terminology_consistency_check", "sources",
                    "uncertainty", "changes", "error_log"):
            assert key in res, key
        print("PASS  pipeline + segmentation + assemble + result schema")


def test_verify_regressions():
    verify = load_module(VERIFY, "lit_verify")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        def mech(src, tr, gl, para_type="paragraph"):
            dump(base / "s.json", {"paragraphs": [{"para_id": "P001", "section": "正文",
                                                   "para_type": para_type, "content": src, "selected": True}]})
            dump(base / "t.json", [{"para_id": "P001", "original": src, "translation": tr}])
            dump(base / "g.json", gl)
            return verify.verify(str(base / "s.json"), str(base / "t.json"), str(base / "g.json"))

        r = mech("Mass was 5 g.", "质量为 5 mg。", [])
        assert r["summary"]["number_missing"] > 0
        r = mech("Temperature was −5 °C.", "温度为 5 °C。", [])
        assert r["summary"]["number_missing"] > 0
        r = mech("Pressure was 100 kPa.", "压力为 100 千帕。", [])
        assert r["summary"]["number_missing"] == 0
        r = mech("See Fig. 1(a) for the catalyst.", "见图 1a 中的催化剂。",
                 [{"term_en": "catalyst", "term_zh": "催化剂"}])
        assert r["summary"]["reference_missing"] == 0
        ref = "[1] Smith, A. Catalyst enthalpy study."
        r = mech(ref, ref, [{"term_en": "catalyst", "term_zh": "催化剂"},
                            {"term_en": "enthalpy", "term_zh": "焓"}], para_type="reference")
        assert r["terminology_consistency_check"]["total_terms_checked"] == 0
        r = mech("m6A regulates expression.", "m6A 调控表达。", [])
        assert r["summary"]["number_missing"] == 0  # m6A 不是 6 + 安培
        r = mech("The result was significant at P < .05.", "结果显著。", [])
        assert r["summary"]["number_missing"] > 0  # 前导小数点 .05 丢失须检出
        r = mech("See [1] and [2].", "见 [2] 和 [1]。", [])
        assert r["summary"]["citation_missing"] == 0
        assert any(x["status"] == "wrong_number" for x in r["verification_report"]["citations"])
        r = mech("Catalysts were tested.", "触媒经测试。", [{"term_en": "catalyst", "term_zh": "催化剂"}])
        assert r["terminology_consistency_check"]["total_terms_checked"] >= 1
        r = mech("Energy was 5 kcal/mol.", "能量为 5 千卡/摩尔。", [])
        assert r["summary"]["number_missing"] == 0  # 规范中文单位不误报
        r = mech("The affinity was -80.32 kcal mol-1.", "亲和能为 -80.32 mol-1。", [])
        assert any(x["status"] == "fail" for x in r["verification_report"]["numbers_units"])
        print("PASS  verify additions (m6A/dot-decimal/citation-order/plural/kcal)")


def test_assembler_guards():
    tp = load_module(TP, "lit_translate")
    empty = {k: [] for k in ("numbers_units", "formulas_equations", "citations",
                             "figure_table_refs", "negation_conditions", "terminology_check")}
    model = {"verification_report": dict(empty, human_review_list=[],
                                          summary={"total_checks": 1, "pass_count": 0,
                                                   "warning_count": 0, "fail_count": 1,
                                                   "overall_pass_rate": 0})}
    report, tcc, issues, errs = tp.merge_verification(model, {})
    assert report["summary"]["fail_count"] == 1  # 不抹掉模型声明的失败
    assert issues >= 1
    result = {"bilingual_paragraphs": []}
    case = {"output_contract": {"required": ["translation"],
                                "properties": {"translation": {"type": "string"}}}}
    errs = tp.apply_output_contract(result, case)
    assert any("类型不符" in e for e in errs)  # 数组不符合 string 声明
    print("PASS  assembler guards (preserve-fail / contract-type)")


if __name__ == "__main__":
    test_pipeline()
    test_verify_regressions()
    test_assembler_guards()
    print("ALL SELF-TESTS PASSED")
