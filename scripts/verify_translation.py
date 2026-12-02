#!/usr/bin/env python3
"""lit-translate 确定性核验器（补充模型的语义核验）。

严格读取输入；检查段号顺序/重复/缺失/空译文/原文对应；术语只统计原文实际
出现的词条；数字按多重集比较；图/表/公式按类型与完整编号比较。否定和限定
词只生成 needs_review 项，不冒充语义判断。

输出同时包含 verification_report、terminology_consistency_check 与摘要，
字段与 resources/output-schema.json 一致。
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

NUMBER = r"[-+−]?(?:\d{1,3}(?:,\d{3})+|\d*\.\d+|\d+)(?:[eE][-+−]?\d+)?"
NUMBER_RE = re.compile(rf"(?<![A-Za-z0-9.]){NUMBER}(?![A-Za-z0-9])")
UNIT_WORDS = (
    "%|kcal/mol|kJ/mol|J/mol|kcal|kJ|cal|J|eV|meV|GeV|MeV|nm|µm|μm|mm|cm|km|m|ms|ns|ps|s|min|h|"
    "hours?|days?|K|°C|°F|Å|Da|kDa|g|mg|kg|µg|μg|ng|L|mL|µL|μL|mol|mmol|µmol|μmol|"
    "M|mM|µM|μM|Pa|kPa|MPa|bar|GHz|MHz|kHz|Hz|W|kW|V|mV|A|mA|fold"
)
NUM_UNIT_RE = re.compile(rf"(?<![A-Za-z0-9.])({NUMBER})\s*({UNIT_WORDS})(?![A-Za-z])")
CITATION_RE = re.compile(r"\[\d+(?:\s*[-,–]\s*\d+)*\]|\([A-Z][A-Za-z&.\- ]+\s*,?\s*(?:19|20)\d{2}[a-z]?\)")
REF_RE = re.compile(
    r"\b(?P<kind>Figures?|Fig\.?|Tables?|Tab\.?|Equations?|Eqs?\.?)\s*"
    r"(?:\(\s*)?(?P<ident>S?\d+(?:[a-z]|\([a-z]\))?(?:\s*[-–,]\s*S?\d+(?:[a-z]|\([a-z]\))?)*)(?:\s*\))?", re.I)
ZH_REF_RE = re.compile(r"(?P<kind>图|表|式)\s*(?:\(\s*)?(?P<ident>S?\d+(?:[a-z]|\([a-z]\))?(?:\s*[-–,]\s*S?\d+(?:[a-z]|\([a-z]\))?)*)(?:\s*\))?", re.I)
NEG_WORDS = ["not", "no", "none", "never", "neither", "nor", "nothing", "without",
             "lack of", "fail to", "cannot", "unable"]
QUAL_WORDS = ["only", "merely", "just", "may", "might", "could", "should", "must",
              "typically", "usually", "often", "rarely", "almost", "approximately",
              "about", "roughly", "around", "at least", "at most", "up to", "respectively"]
UNIT_ALIASES = {
    "μm": {"μm", "µm", "微米"}, "µm": {"μm", "µm", "微米"}, "nm": {"nm", "纳米"},
    "mm": {"mm", "毫米"}, "cm": {"cm", "厘米"}, "m": {"m", "米"}, "km": {"km", "千米", "公里"},
    "K": {"K", "开尔文", "开"}, "°C": {"°C", "℃", "摄氏度"}, "°F": {"°F", "华氏度"},
    "day": {"day", "days", "天", "日"}, "hour": {"hour", "hours", "小时"},
    "h": {"h", "小时"}, "min": {"min", "分钟"}, "s": {"s", "秒"},
    "ms": {"ms", "毫秒"}, "ns": {"ns", "纳秒"}, "ps": {"ps", "皮秒"},
    "g": {"g", "克"}, "mg": {"mg", "毫克"}, "kg": {"kg", "千克", "公斤"},
    "µg": {"µg", "μg", "微克"}, "μg": {"µg", "μg", "微克"}, "ng": {"ng", "纳克"},
    "mL": {"mL", "毫升"}, "L": {"L", "升"}, "µL": {"µL", "μL", "微升"}, "μL": {"µL", "μL", "微升"},
    "Pa": {"Pa", "帕", "帕斯卡"}, "kPa": {"kPa", "千帕"}, "MPa": {"MPa", "兆帕"},
    "bar": {"bar", "巴"}, "mol": {"mol", "摩尔"}, "mmol": {"mmol", "毫摩尔"},
    "kcal/mol": {"kcal/mol", "千卡/摩尔", "千卡每摩尔", "千卡/摩"},
    "kJ/mol": {"kJ/mol", "千焦/摩尔", "千焦每摩尔", "千焦/摩"},
    "J/mol": {"J/mol", "焦耳/摩尔", "焦/摩尔"},
    "kcal": {"kcal", "千卡", "大卡"}, "kJ": {"kJ", "千焦"},
    "cal": {"cal", "卡路里"}, "J": {"J", "焦耳"},
    "M": {"M", "mol/L", "摩尔/升"}, "mM": {"mM", "毫摩尔/升"},
    "Hz": {"Hz", "赫兹"}, "kHz": {"kHz", "千赫兹"}, "MHz": {"MHz", "兆赫兹"}, "GHz": {"GHz", "吉赫兹"},
    "W": {"W", "瓦"}, "kW": {"kW", "千瓦"}, "V": {"V", "伏"}, "mV": {"mV", "毫伏"},
    "A": {"A", "安", "安培"}, "mA": {"mA", "毫安"}, "%": {"%"}, "fold": {"fold", "倍"},
}


def strict_load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def as_list(value, keys):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in keys:
            if isinstance(value.get(key), list):
                return value[key]
    raise ValueError(f"应为数组或含 {keys} 的对象")


def norm_number(value):
    return value.replace(",", "").replace(" ", "").replace("−", "-").lower()


def number_multiset(text):
    """屏蔽引用/图表/公式编号，避免与专门核验器重复计数及子图误报。"""
    chars = list(text)
    for pattern in (CITATION_RE, REF_RE, ZH_REF_RE):
        for match in pattern.finditer(text):
            chars[match.start():match.end()] = " " * (match.end() - match.start())
    masked = "".join(chars)
    return Counter(norm_number(match.group()) for match in NUMBER_RE.finditer(masked))


def norm_citation(value):
    return re.sub(r"\s+", "", value)


def parse_refs(text):
    """返回 {(figure|table|equation, 完整编号): count}；支持中英文标签。"""
    result = Counter()
    for match in REF_RE.finditer(text):
        word = match.group("kind").lower()
        kind = "figure" if word.startswith("fig") else "table" if word.startswith(("tab",)) else "equation"
        ident = re.sub(r"[\s()]", "", match.group("ident")).upper()
        result[(kind, ident)] += 1
    for match in ZH_REF_RE.finditer(text):
        kind = {"图": "figure", "表": "table", "式": "equation"}[match.group("kind")]
        ident = re.sub(r"[\s()]", "", match.group("ident")).upper()
        result[(kind, ident)] += 1
    return result


def ordered_refs(text):
    """按出现顺序返回 [(kind, ident), ...]，用于核对图/表/公式编号顺序。"""
    items = []
    for match in REF_RE.finditer(text):
        word = match.group("kind").lower()
        kind = "figure" if word.startswith("fig") else "table" if word.startswith(("tab",)) else "equation"
        ident = re.sub(r"[\s()]", "", match.group("ident")).upper()
        items.append((match.start(), kind, ident))
    for match in ZH_REF_RE.finditer(text):
        kind = {"图": "figure", "表": "table", "式": "equation"}[match.group("kind")]
        ident = re.sub(r"[\s()]", "", match.group("ident")).upper()
        items.append((match.start(), kind, ident))
    items.sort()
    return [(kind, ident) for _, kind, ident in items]


def snippet(text, match, radius=45):
    start = max(0, match.start() - radius)
    end = min(len(text), match.end() + radius)
    return text[start:end].strip()


def unit_issue(source, target, number, unit):
    """单位按完整 token 匹配，防止 g 误配 mg、m 误配 mm。"""
    key = {"days": "day", "hours": "hour"}.get(unit, unit)
    aliases = UNIT_ALIASES.get(key, {unit})
    for match in NUMBER_RE.finditer(target):
        if norm_number(match.group()) != norm_number(number):
            continue
        nearby = target[max(0, match.start() - 4):min(len(target), match.end() + 14)]
        for alias in aliases:
            if re.search(r"[A-Za-zµμ°Å]", alias):
                if re.search(r"(?<![A-Za-zµμ])" + re.escape(alias) + r"(?![A-Za-z])", nearby):
                    return False
            elif alias in nearby:
                return False
    return True


def verify(source_path, translation_path, glossary_path):
    source = strict_load(source_path)
    paragraphs = source.get("paragraphs", []) if isinstance(source, dict) else as_list(source, ())
    selected = [p for p in paragraphs if p.get("selected", True)]
    translations = as_list(strict_load(translation_path), ("bilingual_paragraphs", "translation"))
    glossary = as_list(strict_load(glossary_path), ("glossary", "terms"))
    translations = [x for x in translations if isinstance(x, dict)]
    by_id = {}
    for item in translations:
        by_id.setdefault(item.get("para_id"), []).append(item)

    source_ids = [p.get("para_id") for p in selected]
    translation_ids = [x.get("para_id") for x in translations]
    counts = Counter(translation_ids)
    duplicates = sorted(k for k, n in counts.items() if k and n > 1)
    missing = [k for k in source_ids if k not in counts]
    extra = [k for k in translation_ids if k not in source_ids]
    empty = [k for k in source_ids if k in by_id and
             (not isinstance(by_id[k][0].get("translation"), str) or not by_id[k][0].get("translation", "").strip())]
    source_by_id = {p["para_id"]: p for p in selected}
    mismatch = [k for k in source_ids if k in by_id and
                (not isinstance(by_id[k][0].get("original"), str)
                 or by_id[k][0].get("original", "").strip() != source_by_id[k]["content"].strip())]
    ordered = [k for k in translation_ids if k in source_ids]
    out_of_order = ordered != [k for k in source_ids if k in ordered]
    aligned = bool(source_ids) and not any((duplicates, missing, extra, empty, mismatch, out_of_order))
    alignment = {"pass": aligned, "source_count": len(source_ids),
                 "translation_count": len(translation_ids), "duplicates": duplicates,
                 "missing": missing, "extra": extra, "empty_translation": empty,
                 "original_mismatch": mismatch, "out_of_order": out_of_order}

    # 术语：词边界匹配，仅统计源文实际出现的术语，按术语聚合位置。
    term_records = {}
    for raw in glossary:
        if not isinstance(raw, dict):
            continue
        en = str(raw.get("term_en", "")).strip()
        zh = str(raw.get("term_zh", "")).strip()
        if not en or not zh:
            continue
        key = en.lower()
        term_records.setdefault(key, {"term_en": en, "expected_zh": zh, "locations": [], "inconsistent_locations": []})
    for paragraph in selected:
        if paragraph.get("para_type") in ("reference", "formula"):
            continue  # 按规定保留原文的对象不要求出现中文术语
        item = by_id.get(paragraph["para_id"], [{}])[0]
        source_text = paragraph.get("content", "")
        target_value = item.get("translation", "")
        target_text = target_value if isinstance(target_value, str) else ""
        for record in term_records.values():
            pattern = r"(?<![A-Za-z])" + re.escape(record["term_en"]) + r"(?:es|s)?(?![A-Za-z])"
            if re.search(pattern, source_text, re.I):
                record["locations"].append(paragraph["para_id"])
                if record["expected_zh"] not in target_text:
                    record["inconsistent_locations"].append(paragraph["para_id"])
    observed = [r for r in term_records.values() if r["locations"]]
    terminology_check = [{"term_en": r["term_en"], "expected_zh": r["expected_zh"],
                          "found_variants": [], "locations": r["inconsistent_locations"],
                          "status": "inconsistent",
                          "note": "机械检查：原文出现但译文未出现锁定译名；需复核是否为目标语言省略或合法变形"}
                         for r in observed if r["inconsistent_locations"]]
    consistent_count = len(observed) - len({x["term_en"] for x in terminology_check})
    consistency = {"total_terms_checked": len(observed), "consistent_terms": consistent_count,
                   "inconsistent_terms": terminology_check,
                   "consistency_rate": round(consistent_count / len(observed), 4) if observed else None}

    number_entries, citation_entries, ref_entries, equation_entries, semantic_entries = [], [], [], [], []
    for paragraph in selected:
        pid = paragraph["para_id"]
        item = by_id.get(pid, [{}])[0]
        source_text = paragraph.get("content", "")
        target_value = item.get("translation", "")
        target_text = target_value if isinstance(target_value, str) else ""

        source_numbers = number_multiset(source_text)
        target_numbers = number_multiset(target_text)
        for value, count in (source_numbers - target_numbers).items():
            number_entries.append({"para_id": pid, "original": value, "translated": "",
                                   "status": "fail", "note": f"数值缺失 {count} 次"})
        for value, count in (target_numbers - source_numbers).items():
            number_entries.append({"para_id": pid, "original": "", "translated": value,
                                   "status": "warning", "note": f"译文额外数值 {count} 次，需确认是否为译注"})
        for match in NUM_UNIT_RE.finditer(source_text):
            number, unit = match.group(1), match.group(2)
            if unit_issue(source_text, target_text, number, unit):
                number_entries.append({"para_id": pid, "original": match.group(),
                                       "translated": "", "status": "fail",
                                       "note": "数值附近的单位未保留且未找到认可的对应译法"})

        source_citations = Counter(norm_citation(x) for x in CITATION_RE.findall(source_text))
        target_citations = Counter(norm_citation(x) for x in CITATION_RE.findall(target_text))
        for value, count in (source_citations - target_citations).items():
            citation_entries.append({"para_id": pid, "original": value, "translated": "",
                                     "status": "missing", "note": f"引用缺失 {count} 次"})
        for value, count in (target_citations - source_citations).items():
            citation_entries.append({"para_id": pid, "original": "", "translated": value,
                                     "status": "wrong_number", "note": f"译文额外引用 {count} 次"})
        source_cit_order = [norm_citation(x) for x in CITATION_RE.findall(source_text)]
        target_cit_order = [norm_citation(x) for x in CITATION_RE.findall(target_text)]
        if (source_cit_order != target_cit_order
                and Counter(source_cit_order) == Counter(target_cit_order)):
            citation_entries.append({"para_id": pid, "original": " ".join(source_cit_order),
                                     "translated": " ".join(target_cit_order),
                                     "status": "wrong_number", "note": "引用顺序与原文不一致"})

        source_refs = parse_refs(source_text)
        target_refs = parse_refs(target_text)
        for (kind, ident), count in (source_refs - target_refs).items():
            entry = {"para_id": pid, "original": f"{kind} {ident}", "translated": "",
                     "status": "missing", "note": f"编号缺失 {count} 次"}
            if kind == "equation":
                entry = {"para_id": pid, "original_id": f"Eq. ({ident})", "translated_id": "",
                         "status": "missing", "note": f"公式编号缺失 {count} 次"}
                equation_entries.append(entry)
            else:
                entry["type"] = kind
                ref_entries.append(entry)
        for (kind, ident), count in (target_refs - source_refs).items():
            entry = {"para_id": pid, "original": "", "translated": f"{kind} {ident}",
                     "type": kind, "status": "wrong_number", "note": f"译文额外编号 {count} 次"}
            if kind == "equation":
                equation_entries.append({"para_id": pid, "original_id": "", "translated_id": f"式({ident})",
                                         "status": "mismatch", "note": entry["note"]})
            else:
                ref_entries.append(entry)
        source_ref_order = ordered_refs(source_text)
        target_ref_order = ordered_refs(target_text)
        if (source_ref_order != target_ref_order
                and Counter(source_ref_order) == Counter(target_ref_order)):
            if any(k == "equation" for k, _ in source_ref_order):
                equation_entries.append({
                    "para_id": pid,
                    "original_id": " ".join(i for k, i in source_ref_order if k == "equation"),
                    "translated_id": " ".join(i for k, i in target_ref_order if k == "equation"),
                    "status": "mismatch", "note": "公式编号顺序与原文不一致"})
            if any(k != "equation" for k, _ in source_ref_order):
                ref_entries.append({
                    "para_id": pid,
                    "original": " ".join(f"{k} {i}" for k, i in source_ref_order if k != "equation"),
                    "translated": " ".join(f"{k} {i}" for k, i in target_ref_order if k != "equation"),
                    "type": "figure", "status": "wrong_number", "note": "图/表编号顺序与原文不一致"})

        for word in NEG_WORDS + QUAL_WORDS:
            for match in re.finditer(r"\b" + re.escape(word) + r"\b", source_text, re.I):
                semantic_entries.append({"para_id": pid, "original_snippet": snippet(source_text, match),
                                         "translated_snippet": "",
                                         "check_type": "negation" if word in NEG_WORDS else "qualifier",
                                         "status": "needs_review",
                                         "note": "机械定位，仅提示模型/人工核验语义，不代表已判定通过"})

    review = ([f"{x['para_id']}: 数值/单位问题 {x.get('original') or x.get('translated')}" for x in number_entries]
              + [f"{x['para_id']}: 引用问题 {x.get('original') or x.get('translated')}" for x in citation_entries]
              + [f"{x['para_id']}: 图表编号问题" for x in ref_entries]
              + [f"{x['para_id']}: 公式编号问题" for x in equation_entries]
              + [f"术语 {x['term_en']} 译名待复核（位置: {','.join(x.get('locations', []))}）" for x in terminology_check])
    all_entries = number_entries + citation_entries + ref_entries + equation_entries + semantic_entries + terminology_check
    fail_count = sum(1 for x in all_entries if x.get("status") in
                     ("fail", "missing", "mismatch", "wrong_number", "inconsistent"))
    warning_count = sum(1 for x in all_entries if x.get("status") in ("warning", "needs_review"))
    report = {
        "paragraph_alignment": alignment,
        "verification_report": {
            "numbers_units": number_entries, "formulas_equations": equation_entries,
            "citations": citation_entries, "figure_table_refs": ref_entries,
            "negation_conditions": semantic_entries, "terminology_check": terminology_check,
            "human_review_list": list(dict.fromkeys(review)),
            "summary": {"total_checks": len(all_entries), "pass_count": 0,
                        "warning_count": warning_count, "fail_count": fail_count,
                        "overall_pass_rate": None},
        },
        "terminology_consistency_check": consistency,
        "summary": {"aligned": aligned, "terminology_consistency_rate": consistency["consistency_rate"],
                    "number_missing": sum(1 for x in number_entries if x["status"] == "fail"),
                    "citation_missing": sum(1 for x in citation_entries if x["status"] == "missing"),
                    "reference_missing": sum(1 for x in ref_entries if x["status"] == "missing"),
                    "formula_missing": sum(1 for x in equation_entries if x["status"] == "missing"),
                    "negation_flags": len(semantic_entries)},
        "error_log": [],
    }
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--translation", required=True)
    parser.add_argument("--glossary", required=True)
    parser.add_argument("--report", default="verify_mechanical.json")
    args = parser.parse_args()
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        report = verify(args.source, args.translation, args.glossary)
    except Exception as exc:  # 任何核验异常都落盘并非零退出，不伪造通过
        report = {"verification_report": {"human_review_list": [str(exc)]},
                  "summary": {"aligned": False}, "error_log": [f"核验输入错误: {exc}"]}
        with open(report_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=1)
        print(f"[verify] ERROR: {exc}", file=sys.stderr)
        return 2
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=1)
    summary = report["summary"]
    print(f"[verify] aligned={summary['aligned']} term_rate={summary['terminology_consistency_rate']} "
          f"num={summary['number_missing']} cit={summary['citation_missing']} "
          f"ref={summary['reference_missing']} eq={summary['formula_missing']} -> {report_path}")
    hard_issues = (summary["number_missing"] + summary["citation_missing"]
                   + summary["reference_missing"] + summary["formula_missing"]
                   + len(report["terminology_consistency_check"]["inconsistent_terms"]))
    return 0 if summary["aligned"] and hard_issues == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
