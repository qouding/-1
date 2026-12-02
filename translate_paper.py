#!/usr/bin/env python3
"""lit-translate 的确定性工作流骨架。

默认：从 /input/case.json、task.md 和实际材料中发现源文献，分段并写
WORK_DIR/paragraphs.json。PDF 优先于题面文本，绝不把整份 task.md 当正文。

--extract PDF：仅抽取并打印文本。
--assemble：归一化 WORK_DIR 中间结果，合并模型/机械核验，检查覆盖与状态，
            写 OUTPUT_DIR/result.json 和 bilingual.md。

模型负责术语抽取、翻译与语义核验；本脚本不生成或伪造译文。
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

INPUT_DIR = Path(os.environ.get("INPUT_DIR", "/input"))
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", "/app/output"))
WORK_DIR = Path(os.environ.get("WORK_DIR", "/app/work"))
RESOURCE_DIR = Path(__file__).resolve().parent / "resources"
TEXT_KEYS = ("source_text", "paper_text", "full_text", "text", "content", "body")
PDF_RE = re.compile(r"[^\s\"'<>\[\]()`]+?\.pdf\b", re.I)


class SourceError(RuntimeError):
    pass


def log(message):
    print(f"[lit-translate] {message}", flush=True)


def read_json(path, default=None, strict=False):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        if strict:
            raise
        return default
    except (OSError, json.JSONDecodeError) as exc:
        if strict:
            raise ValueError(f"无法读取 JSON {path}: {exc}") from exc
        return default


def load_case():
    case = read_json(INPUT_DIR / "case.json", {}, strict=True)
    if not isinstance(case, dict):
        raise ValueError("case.json 顶层必须为对象")
    return case


def read_work_json(name, default):
    """缺文件由调用方记录；损坏文件也返回明确错误，不静默伪装为空报告。"""
    path = WORK_DIR / name
    if not path.exists():
        return default, None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle), None
    except (OSError, json.JSONDecodeError) as exc:
        return default, f"中间文件 {name} 无法解析: {exc}"


def load_task():
    path = INPUT_DIR / "task.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def clean_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"([A-Za-z])-\s*\n\s*([a-z])", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def case_source_text(case):
    """只从明确的正文容器读取文本，不读 output_contract 或题面字段。"""
    containers = [case]
    for key in ("paper", "material", "input", "source"):
        if isinstance(case.get(key), dict):
            containers.append(case[key])
    candidates = []
    for container in containers:
        for key in TEXT_KEYS:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                candidates.append(value)
    return max(candidates, key=len) if candidates else ""


def task_source_text(task):
    """仅接受显式正文块；围栏正文优先，避免标签与围栏重复抽取。"""
    fenced = re.findall(r"```(?:text|plain|markdown|md)?\s*\n(.*?)```", task, re.DOTALL | re.IGNORECASE)
    blocks = fenced
    if not blocks:
        blocks = re.findall(r"(?:原文|Source text|Paper text|正文)\s*[:：]\s*\n(.*?)(?:\n###|\n##|\n---|\Z)",
                            task, re.DOTALL | re.IGNORECASE)
    unique = []
    for block in blocks:
        cleaned = block.strip()
        if cleaned and cleaned not in unique:
            unique.append(cleaned)
    return "\n\n".join(unique)


def resolve_path(raw):
    raw = raw.strip().strip("\"'`")
    path = Path(raw)
    candidates = [path] if path.is_absolute() else [INPUT_DIR / path, Path.cwd() / path]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def discover_pdfs(case, task):
    """递归发现声明的 PDF，并扫描 /input；返回 (paths, warnings)。"""
    declared, warnings = [], []

    def visit(value):
        if isinstance(value, dict):
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, str):
            if value.strip().lower().endswith(".pdf"):
                declared.append(value.strip())
            declared.extend(PDF_RE.findall(value))

    visit(case)
    visit(task)
    for resource_file in (INPUT_DIR / "environment" / "resources.yaml",
                          Path("environment/resources.yaml")):
        if resource_file.exists():
            declared.extend(PDF_RE.findall(resource_file.read_text(encoding="utf-8", errors="ignore")))

    paths = []
    for raw in declared:
        resolved = resolve_path(raw)
        if resolved and resolved not in paths:
            paths.append(resolved)
        elif not resolved:
            warnings.append(f"声明的 PDF 不存在或不可读: {raw}")
    if INPUT_DIR.exists():
        for candidate in sorted(INPUT_DIR.rglob("*")):
            if not candidate.is_file() or candidate.suffix.lower() != ".pdf":
                continue
            resolved = candidate.resolve()
            if resolved not in paths:
                paths.append(resolved)
    return paths, warnings


def read_pdf(path):
    """返回带页码的文本块；优先保留布局与正确栏序，空文本继续回退。"""
    errors = []
    try:
        import fitz
        document = fitz.open(path)
        blocks = []
        for page_number, page in enumerate(document, 1):
            width = page.rect.width or 1.0
            page_blocks = []
            for block in page.get_text("blocks"):
                if len(block) < 7 or block[6] != 0:
                    continue
                text = clean_text(block[4])
                if not text:
                    continue
                x0, y0, x1, y1 = block[:4]
                column = "full" if (x1 - x0) > 0.60 * width else ("left" if (x0 + x1) / 2 < width / 2 else "right")
                page_blocks.append({"page": page_number, "column": column,
                                    "bbox": [x0, y0, x1, y1], "text": text})
            # 通栏块作为栏带边界；带内先左栏后右栏，避免按 y 坐标交错。
            page_blocks.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
            band = []
            for block in page_blocks:
                if block["column"] == "full":
                    band.sort(key=lambda item: (item["column"] == "right", item["bbox"][1]))
                    blocks.extend(band)
                    band = []
                    blocks.append(block)
                else:
                    band.append(block)
            band.sort(key=lambda item: (item["column"] == "right", item["bbox"][1]))
            blocks.extend(band)
        page_count = document.page_count
        document.close()
        if blocks:
            return {"backend": "pymupdf", "page_count": page_count, "blocks": blocks, "errors": []}
        errors.append("pymupdf: 未抽到文本")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"pymupdf: {exc}")

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as handle:
            temporary = handle.name
        # 默认阅读顺序比 -layout 更适合连续正文；表格结构由模型另行核验。
        subprocess.run(["pdftotext", "-enc", "UTF-8", str(path), temporary], check=True,
                       capture_output=True, text=True)
        raw = Path(temporary).read_text(encoding="utf-8", errors="ignore")
        blocks = []
        for page_number, page_text in enumerate(raw.split("\f"), 1):
            text = clean_text(page_text)
            if text:
                blocks.extend(split_plain_blocks(text, page_number))
        if blocks:
            return {"backend": "pdftotext", "page_count": len(raw.split("\f")), "blocks": blocks, "errors": []}
        errors.append("pdftotext: 未抽到文本")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"pdftotext: {exc}")
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)

    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        blocks = []
        for page_number, page in enumerate(reader.pages, 1):
            try:
                raw_text = page.extract_text(extraction_mode="layout")
            except (TypeError, ValueError):
                raw_text = page.extract_text()
            text = clean_text(raw_text or "")
            if text:
                blocks.extend(split_plain_blocks(text, page_number))
        if blocks:
            return {"backend": "pypdf", "page_count": len(reader.pages), "blocks": blocks, "errors": []}
        errors.append("pypdf: 未抽到文本")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"pypdf: {exc}")
    return {"backend": None, "page_count": 0, "blocks": [], "errors": errors}


SECTION_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*[.)]?\s+)?(?:abstract|keywords?|introduction|background|"
    r"related work|methods?|methodology|materials and methods|experimental|"
    r"results?(?: and discussion)?|discussion|conclusions?|acknowledg\w*|"
    r"references?|bibliography|supplementary (?:material|information))\s*[:：.]?$",
    re.I)
CAPTION_RE = re.compile(r"^(?:figures?|fig\.?|tables?|tab\.?)\s*S?\d+", re.I)
FORMULA_RE = re.compile(r"^(?:\\begin\{(?:equation|align|gather|multline)\*?\}|\\\[|\$\$)")
REFERENCE_RE = re.compile(r"^(?:\[\d+\]|\d+[.)])\s+[A-Z]")


def classify_block(text, section, page, seen_content):
    stripped = text.strip()
    if SECTION_RE.match(stripped):
        return "heading", re.sub(r"^#+\s*", "", stripped).rstrip(":：.")
    if page == 1 and not seen_content and len(stripped) < 600:
        return "title", section
    if CAPTION_RE.match(stripped):
        return "caption", section
    if FORMULA_RE.match(stripped):
        return "formula", section
    normalized_section = re.sub(r"^\d+(?:\.\d+)*[.)]?\s+", "", section).lower()
    if normalized_section.startswith(("reference", "bibliography")) and REFERENCE_RE.match(stripped):
        return "reference", section
    if section.lower() == "abstract":
        return "abstract", section
    if section.lower().startswith("keyword"):
        return "keywords", section
    return "paragraph", section


def split_plain_blocks(text, page=1):
    """无坐标文本按空行与结构边界切段，保留页码。

    除空行外，还在章节标题、图注/表注、公式环境和参考文献条目前切分；
    普通换行仍视为同一段，避免把 PDF 的硬换行误拆成多个段落。
    """
    blocks = []
    buffer = []

    def flush():
        content = clean_text("\n".join(buffer))
        buffer.clear()
        if content:
            blocks.append({"page": page, "column": "unknown", "bbox": None, "text": content})

    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if SECTION_RE.match(stripped) or FORMULA_RE.match(stripped):
            flush()
            buffer.append(stripped)
            flush()
            continue
        if CAPTION_RE.match(stripped) or REFERENCE_RE.match(stripped):
            flush()
            buffer.append(stripped)
            continue
        buffer.append(stripped)
    flush()
    return blocks


def clean_page_furniture(blocks):
    """删除跨页重复 URL/DOI 页眉、纯页码与开放获取标记，保留其余行。"""
    from collections import defaultdict
    line_pages = defaultdict(set)
    for block in blocks:
        for line in block["text"].split("\n"):
            normalized = re.sub(r"^\d+\s+", "", line.strip())
            if normalized:
                line_pages[normalized].add(block["page"])
    cleaned = []
    for block in blocks:
        kept = []
        for line in block["text"].split("\n"):
            stripped = line.strip()
            normalized = re.sub(r"^\d+\s+", "", stripped)
            repeated = len(line_pages.get(normalized, ())) >= 3
            furniture = (re.fullmatch(r"\d{1,3}", stripped) or stripped.upper() == "OPEN"
                         or (repeated and re.search(r"(?:https?://|www\.|doi\.org|scientific reports\s*\|)",
                                                    normalized, re.I)))
            if not furniture and stripped:
                kept.append(stripped)
        if kept:
            item = dict(block)
            item["text"] = clean_text("\n".join(kept))
            cleaned.append(item)
    return cleaned


def consolidate_dense_tables(blocks):
    """在块密度高的页面合并连续短表格单元格，避免每格成为一个正文段。

    仅对单页至少 12 块且连续至少 4 个短块生效；其他段落保持原样。
    返回 (blocks, 重组页码)。这是布局启发式，需在 warnings 中披露。
    """
    by_page = defaultdict(list)
    for block in blocks:
        by_page[block["page"]].append(block)
    result, changed_pages = [], []
    for page in sorted(by_page):
        page_blocks = by_page[page]
        if len(page_blocks) < 12:
            result.extend(page_blocks)
            continue
        run = []

        def flush_run():
            if len(run) >= 4:
                combined = dict(run[0])
                combined["text"] = " | ".join(item["text"].replace("\n", " ") for item in run)
                combined["table"] = True
                result.append(combined)
            else:
                result.extend(run)
            run.clear()

        for block in page_blocks:
            text = block["text"].strip()
            structural = (SECTION_RE.match(text) or CAPTION_RE.match(text) or FORMULA_RE.match(text)
                          or REFERENCE_RE.match(text))
            short_cell = len(text) <= 180 and len(text.split()) <= 24
            if not structural and short_cell:
                run.append(block)
            else:
                flush_run()
                result.append(block)
        flush_run()
        if any(block.get("table") for block in result if block["page"] == page):
            changed_pages.append(page)
    return result, changed_pages


def assign_paragraph_ids(blocks):
    """分类并分配稳定 ID；合并明显跨块续段，保留定位数组。"""
    paragraphs = []
    counters = Counter()
    section = "正文"
    seen_content = False
    prefixes = {"title": "T", "abstract": "A", "keywords": "K", "heading": "H",
                "paragraph": "P", "caption": "C", "formula": "F", "reference": "R"}
    for block in blocks:
        text = block["text"]
        if block.get("table"):
            kind, new_section = "caption", section
        else:
            kind, new_section = classify_block(text, section, block["page"], seen_content)
        section = new_section
        seen_content = True
        if (paragraphs and kind == "paragraph" and paragraphs[-1]["para_type"] in ("paragraph", "abstract")
                and not re.search(r"[.!?。！？;；:：]$", paragraphs[-1]["content"])
                and re.match(r"^[a-z,(]", text)):
            previous = paragraphs[-1]
            previous["content"] = clean_text(previous["content"] + " " + text)
            previous["locators"].append({"page": block["page"], "column": block["column"]})
            continue
        counters[kind] += 1
        paragraphs.append({
            "para_id": f"{prefixes[kind]}{counters[kind]:03d}",
            "section": section,
            "para_type": kind,
            "content": text,
            "page": block["page"],
            "column": block["column"],
            "locators": [{"page": block["page"], "column": block["column"]}],
            "selected": True,
        })
    return paragraphs


def target_range_from(case):
    for key in ("target_range", "range", "translation_range", "scope"):
        value = case.get(key)
        if isinstance(value, (str, int)):
            return str(value)
    return "全文"


def apply_target_range(paragraphs, target_range):
    """支持 P 段区间、正文序号区间与章节名；无法识别时保持全文并告警。"""
    value = (target_range or "全文").strip()
    if value.lower() in ("", "全文", "full", "full_text", "all", "entire paper"):
        return []
    selected_ids = set()
    match = re.fullmatch(r"([Pp])(\d+)\s*[-–~]\s*(?:[Pp])?(\d+)", value)
    if match:
        lo, hi = int(match.group(2)), int(match.group(3))
        selected_ids = {f"P{i:03d}" for i in range(lo, hi + 1)}
    else:
        match = re.fullmatch(r"(?:第)?\s*(\d+)\s*[-–~]\s*(\d+)\s*(?:段)?", value)
        if match:
            lo, hi = int(match.group(1)), int(match.group(2))
            body = [p["para_id"] for p in paragraphs if p["para_type"] == "paragraph"]
            selected_ids = set(body[lo - 1:hi])
        else:
            needle = value.lower()
            selected_ids = {p["para_id"] for p in paragraphs
                            if needle in p["section"].lower() or needle in p["para_type"].lower()}
    actual_ids = {p["para_id"] for p in paragraphs}
    matched = selected_ids & actual_ids
    if not matched:
        return [f"target_range={value!r} 未命中任何实际段落，为避免漏译仍保留全文"]
    warnings = []
    if selected_ids - actual_ids:
        warnings.append(f"target_range={value!r} 含不存在的段号，已按实际交集处理")
    for paragraph in paragraphs:
        paragraph["selected"] = paragraph["para_id"] in matched
    return warnings


def load_base_glossary(source_text=""):
    """只返回原文实际出现的内置术语，并计算真实首次段号由调用方补充。"""
    path = RESOURCE_DIR / "common-scientific-glossary.csv"
    if not path.exists():
        return []
    terms = []
    with open(path, encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            en, zh = row.get("term_en", "").strip(), row.get("term_zh", "").strip()
            if en and zh and re.search(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])",
                                       source_text, re.I):
                terms.append({"term_en": en, "term_zh": zh,
                              "category": row.get("category", "其他专有名词").strip() or "其他专有名词",
                              "abbreviation": None, "occurrences": 0, "first_seen": "",
                              "source": "auto_extract", "confidence": "high",
                              "translation_basis": "内置通用词表"})
    return terms


def discover_and_segment():
    case = load_case()
    task = load_task()
    case_id = str(case.get("case_id") or case.get("id") or case.get("identifier") or "unknown")
    target_range = target_range_from(case)
    pdfs, warnings = discover_pdfs(case, task)
    errors = []
    source = {"kind": None, "path": None, "backend": None, "page_count": 0, "ocr": False}
    identifier = str(case.get("title") or case.get("paper_title") or case.get("doi") or case_id)
    blocks = []

    # Harbor 的 PDF 是事实依据；逐个尝试，损坏/扫描首文件不阻断后续材料。
    if pdfs:
        pdf_failures = []
        for pdf_path in pdfs:
            pdf_data = read_pdf(pdf_path)
            if pdf_data["blocks"]:
                blocks = pdf_data["blocks"]
                source = {"kind": "pdf", "path": str(pdf_path), "backend": pdf_data["backend"],
                          "page_count": pdf_data["page_count"], "ocr": False}
                break
            pdf_failures.append(f"{pdf_path}: " + "；".join(pdf_data["errors"]))
        if blocks and pdf_failures:
            warnings.extend(f"未采用的 PDF: {item}" for item in pdf_failures)
        if not blocks:
            errors.extend(pdf_failures)
            source = {"kind": "pdf", "path": str(pdfs[0]), "backend": None,
                      "page_count": 0, "ocr": "required"}
            errors.append("所有 PDF 均无可用文本层，需要 OCR；不得用 task.md 代替原文")

    if not blocks:
        text = case_source_text(case)
        origin = "case.json"
        if not text.strip():
            text = task_source_text(task)
            origin = "task.md_explicit_block"
        if text.strip() and not pdfs:
            blocks = split_plain_blocks(text)
            source = {"kind": "text", "path": origin, "backend": "plain_text",
                      "page_count": 1, "ocr": False}
        elif text.strip() and pdfs and source.get("ocr") == "required":
            # 有明确正文文本时可降级使用，但必须标注 PDF 未解析。
            blocks = split_plain_blocks(text)
            source["fallback_text"] = origin
            warnings.append("PDF 未解析，改用明确正文文本；结果应标 partial")

    blocks = clean_page_furniture(blocks)
    blocks, table_pages = consolidate_dense_tables(blocks)
    if table_pages:
        warnings.append(f"密集表格页已按连续单元格自动重组（| 分隔），需抽查: {table_pages}")
    paragraphs = assign_paragraph_ids(blocks)
    warnings.extend(apply_target_range(paragraphs, target_range))
    document = {"case_id": case_id, "identifier": identifier, "source": source,
                "target_range": target_range, "paragraphs": paragraphs,
                "warnings": warnings, "errors": errors}
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with open(WORK_DIR / "paragraphs.json", "w", encoding="utf-8") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=1)
    # 同时落一份内置候选术语，供模型增删与定位，不直接宣称完成术语表。
    full_text = "\n".join(p["content"] for p in paragraphs)
    with open(WORK_DIR / "base_glossary_candidates.json", "w", encoding="utf-8") as handle:
        json.dump(load_base_glossary(full_text), handle, ensure_ascii=False, indent=1)
    log(f"{identifier[:60]} | {len(paragraphs)} paragraphs | {source['kind']} -> {WORK_DIR}/paragraphs.json")
    if not paragraphs:
        raise SourceError("未发现可翻译正文；" + "；".join(errors + warnings))
    return document


# ---------------- assembly ----------------

def as_list(value, keys):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in keys:
            if isinstance(value.get(key), list):
                return value[key]
    return []


def normalize_uncertainty(value):
    return {"low": "低", "medium": "中", "high": "高"}.get(str(value).lower(), value or "低")


def normalize_glossary(value):
    terms = as_list(value, ("glossary", "terms"))
    normalized = []
    for term in terms:
        if not isinstance(term, dict):
            continue
        item = dict(term)
        item["term_en"] = str(item.get("term_en") or "").strip()
        item["term_zh"] = str(item.get("term_zh") or "").strip()
        if not item["term_en"] or not item["term_zh"]:
            continue
        item["category"] = str(item.get("category") or "其他专有名词")
        item["first_seen"] = str(item.get("first_seen") or item.get("first_seen_para") or "")
        item["source"] = item.get("source") if item.get("source") in ("auto_extract", "user_provided", "verified") else "auto_extract"
        item["confidence"] = item.get("confidence") if item.get("confidence") in ("high", "medium", "low") else "medium"
        try:
            item["occurrences"] = max(0, int(item.get("occurrences") or 0))
        except (TypeError, ValueError):
            item["occurrences"] = 0
        item["translation_basis"] = str(item.get("translation_basis") or "待确认")
        normalized.append(item)
    return normalized


def coverage_check(paragraphs, translations):
    selected = [p for p in paragraphs if p.get("selected", True)]
    selected_ids = [p["para_id"] for p in selected]
    ids = [t.get("para_id") for t in translations]
    counts = Counter(ids)
    duplicates = sorted(key for key, count in counts.items() if key and count > 1)
    missing = [key for key in selected_ids if key not in counts]
    extra = [key for key in ids if key not in selected_ids]
    empty = [t.get("para_id") for t in translations
             if t.get("para_id") in selected_ids and
             (not isinstance(t.get("translation"), str) or not t.get("translation", "").strip())]
    mismatch = []
    source_by_id = {p["para_id"]: p for p in selected}
    for item in translations:
        key = item.get("para_id")
        if key in source_by_id and (not isinstance(item.get("original"), str)
                                    or item.get("original", "").strip() != source_by_id[key]["content"].strip()):
            mismatch.append(key)
    ordered = [key for key in ids if key in selected_ids]
    out_of_order = ordered != [key for key in selected_ids if key in ordered]
    return {"selected_ids": selected_ids, "duplicates": duplicates, "missing": missing,
            "extra": extra, "empty": empty, "original_mismatch": sorted(set(mismatch)),
            "out_of_order": out_of_order,
            "translated_count": len({t.get("para_id") for t in translations
                                     if t.get("para_id") in selected_ids and str(t.get("translation", "")).strip()})}


def merge_verification(model, mechanical):
    model = model if isinstance(model, dict) else {}
    mechanical = mechanical if isinstance(mechanical, dict) else {}
    model_report = model.get("verification_report", model if "numbers_units" in model else {})
    mech_report = mechanical.get("verification_report", {})
    if not isinstance(model_report, dict):
        model_report = {}
    if not isinstance(mech_report, dict):
        mech_report = {}
    report = {}
    list_keys = ("numbers_units", "formulas_equations", "citations", "figure_table_refs",
                 "negation_conditions", "terminology_check")
    fail_status = {"fail", "missing", "mismatch", "wrong_number", "negation_lost",
                   "condition_missing", "wrong_direction", "inconsistent"}
    warning_status = {"warning", "needs_review"}
    fail_count = 0
    warning_count = 0
    total = 0
    passed = 0
    for key in list_keys:
        entries = []
        for source in (model_report.get(key, []), mech_report.get(key, [])):
            if isinstance(source, list):
                entries.extend(x for x in source if isinstance(x, dict))
        report[key] = entries
        total += len(entries)
        for entry in entries:
            status = entry.get("status")
            if status in ("pass", "consistent"):
                passed += 1
            if status in fail_status:
                fail_count += 1
            elif status in warning_status:
                warning_count += 1
    review = []
    for source in (model_report, mech_report):
        values = source.get("human_review_list", []) if isinstance(source, dict) else []
        if isinstance(values, list):
            review.extend(str(x) for x in values)
    model_summary = model_report.get("summary", {}) if isinstance(model_report.get("summary"), dict) else {}
    review.extend(str(x) for x in model_summary.get("human_review_needed", []))
    report["human_review_list"] = list(dict.fromkeys(review))
    # 不抹掉任一核验源自行声明的统计：模型可能在数组未逐条展开时只给出 summary。
    declared = {"total_checks": total, "pass_count": passed,
                "warning_count": warning_count, "fail_count": fail_count}
    for source in (model_report, mech_report):
        summary = source.get("summary", {}) if isinstance(source, dict) else {}
        if isinstance(summary, dict):
            for key in ("total_checks", "pass_count", "warning_count", "fail_count"):
                try:
                    declared[key] = max(int(declared[key]), int(summary.get(key) or 0))
                except (TypeError, ValueError):
                    pass
    declared["pass_count"] = max(0, min(declared["pass_count"],
                                         declared["total_checks"] - declared["fail_count"] - declared["warning_count"]))
    total = declared["total_checks"]
    passed = declared["pass_count"]
    warning_count = declared["warning_count"]
    fail_count = declared["fail_count"]
    report["summary"] = {"total_checks": total, "pass_count": passed,
                         "warning_count": warning_count, "fail_count": fail_count,
                         "overall_pass_rate": round(passed / total, 4) if total else None}
    issue_count = fail_count + warning_count
    tcc = (mechanical.get("terminology_consistency_check") or model.get("terminology_consistency_check")
           or {"total_terms_checked": 0, "consistent_terms": 0,
               "inconsistent_terms": [], "consistency_rate": None})
    if not isinstance(tcc, dict):
        tcc = {}
    tcc.setdefault("total_terms_checked", 0)
    tcc.setdefault("consistent_terms", 0)
    tcc.setdefault("inconsistent_terms", [])
    tcc.setdefault("consistency_rate", None)
    errors = []
    for source in (model, mechanical):
        if isinstance(source.get("error_log"), list):
            errors.extend(str(x) for x in source["error_log"])
    return report, tcc, issue_count, errors


def _json_type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _json_type_ok(value, declared_type):
    declared_type = str(declared_type).lower()
    if declared_type == "array":
        return isinstance(value, list)
    if declared_type == "object":
        return isinstance(value, dict)
    if declared_type == "string":
        return isinstance(value, str)
    if declared_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if declared_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if declared_type == "boolean":
        return isinstance(value, bool)
    if declared_type == "null":
        return value is None
    return True  # 未知类型不判错，避免误伤


def apply_output_contract(result, case):
    """保留输入声明的必需字段并尽量校验类型；无法映射或类型不符时显式记错。"""
    contract = case.get("output_contract")
    if not isinstance(contract, dict):
        return []
    required = []
    if isinstance(contract.get("required"), list):
        required = [str(x) for x in contract["required"]]
    elif isinstance(contract.get("fields"), list):
        required = [str(x) for x in contract["fields"]]
    elif isinstance(contract.get("properties"), dict):
        required = [str(x) for x in contract["properties"]]
    props = contract.get("properties")
    if isinstance(contract.get("schema"), dict):
        props = contract["schema"].get("properties", props)
    if not isinstance(props, dict):
        props = {}
    aliases = {"translation": "bilingual_paragraphs", "paragraphs": "bilingual_paragraphs",
               "terms": "glossary", "evidence": "sources", "uncertainties": "uncertainty",
               "change_records": "changes", "errors": "error_log"}
    errors = []
    for field in required:
        if field in result:
            value = result[field]
        else:
            alias = aliases.get(field)
            if alias and alias in result:
                value = result[alias]
                result[field] = value
            else:
                result[field] = None
                errors.append(f"output_contract 字段 {field!r} 无法自动映射，需人工补充")
                continue
        declared = props.get(field, {}) if isinstance(props.get(field), dict) else {}
        declared_type = declared.get("type")
        if declared_type and not _json_type_ok(value, declared_type):
            errors.append(f"output_contract 字段 {field!r} 类型不符：声明 {declared_type}，实际 {_json_type_name(value)}")
    return errors


def validate_result(result):
    required = ("case_id", "status", "summary", "glossary", "bilingual_paragraphs",
                "verification_report", "terminology_consistency_check", "sources",
                "uncertainty", "changes", "error_log")
    missing = [key for key in required if key not in result]
    if missing:
        raise ValueError(f"result.json 缺字段: {missing}")
    if result["status"] not in ("success", "partial", "failed"):
        raise ValueError("非法 status")
    for key in ("glossary", "bilingual_paragraphs", "sources", "uncertainty", "changes", "error_log"):
        if not isinstance(result[key], list):
            raise ValueError(f"{key} 必须为数组")
    for key in ("total_paragraphs", "translated_paragraphs", "terminology_count", "verification_issues", "uncertainty_count"):
        if not isinstance(result["summary"].get(key), int):
            raise ValueError(f"summary.{key} 必须为整数")
    paragraph_fields = ("para_id", "section", "para_type", "original", "translation", "word_count",
                        "char_count", "translation_notes", "uncertainty", "uncertainty_reason",
                        "back_refs", "terminology_used", "source_locator")
    for index, item in enumerate(result["bilingual_paragraphs"]):
        if not isinstance(item, dict) or any(key not in item for key in paragraph_fields):
            raise ValueError(f"bilingual_paragraphs[{index}] 字段不完整")
        if item["uncertainty"] not in ("低", "中", "高"):
            raise ValueError(f"bilingual_paragraphs[{index}] uncertainty 非法")
        if not isinstance(item["original"], str) or not isinstance(item["translation"], str):
            raise ValueError(f"bilingual_paragraphs[{index}] original/translation 必须为字符串")
        for key in ("translation_notes", "back_refs", "terminology_used"):
            if not isinstance(item[key], list):
                raise ValueError(f"bilingual_paragraphs[{index}].{key} 必须为数组")
    for key in ("numbers_units", "formulas_equations", "citations", "figure_table_refs",
                "negation_conditions", "terminology_check", "human_review_list"):
        if not isinstance(result["verification_report"].get(key), list):
            raise ValueError(f"verification_report.{key} 必须为数组")
    for key in ("total_terms_checked", "consistent_terms", "inconsistent_terms", "consistency_rate"):
        if key not in result["terminology_consistency_check"]:
            raise ValueError(f"terminology_consistency_check 缺 {key}")


def assemble():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    case = load_case()
    data_intermediates = ("paragraphs.json", "glossary.json", "translation.json")
    optional_intermediates = ("verification.json", "verify_mechanical.json")
    missing_data = [name for name in data_intermediates if not (WORK_DIR / name).exists()]
    missing_verification = [name for name in optional_intermediates if not (WORK_DIR / name).exists()]
    load_errors = []

    def work_load(name, default):
        value, error = read_work_json(name, default)
        if error:
            load_errors.append(error)
        return value

    document = work_load("paragraphs.json", {})
    paragraphs = document.get("paragraphs", []) if isinstance(document, dict) else []
    glossary = normalize_glossary(work_load("glossary.json", []))
    raw_translations = as_list(work_load("translation.json", []),
                               ("bilingual_paragraphs", "translation"))
    translations = [dict(x) for x in raw_translations if isinstance(x, dict)]
    model_verification = work_load("verification.json", {})
    mechanical = work_load("verify_mechanical.json", {})
    verification, consistency, issue_count, verify_errors = merge_verification(model_verification, mechanical)

    source_by_id = {p["para_id"]: p for p in paragraphs}
    normalized = []
    normalization_errors = []
    normalization_changes = []
    if len(translations) != len(raw_translations):
        normalization_errors.append("translation.json 含非对象条目，已忽略")
    valid_para_types = {"title", "abstract", "keywords", "heading", "paragraph", "caption", "formula", "reference"}
    for item in translations:
        key = item.get("para_id")
        source = source_by_id.get(key, {})
        if not isinstance(key, str) or not key:
            normalization_errors.append("译文存在空或非字符串 para_id")
            key = str(key or "")
            item["para_id"] = key
        item["section"] = str(item.get("section") or source.get("section", ""))
        para_type = item.get("para_type") or source.get("para_type", "paragraph")
        if para_type not in valid_para_types:
            normalization_changes.append({"what": f"{key}: para_type={para_type!r} 非法，已回退为源段类型", "why": "可恢复字段"})
            para_type = source.get("para_type", "paragraph")
        item["para_type"] = para_type
        if "original" not in item:
            item["original"] = source.get("content", "")
            normalization_changes.append({"what": f"{key}: 从源段补齐 original", "why": "该字段是冗余原文定位字段"})
        elif not isinstance(item.get("original"), str) or item["original"].strip() != source.get("content", "").strip():
            normalization_errors.append(f"{key}: original 为空、类型错误或不同于源段")
            item["original"] = source.get("content", "")
        translation = item.get("translation")
        if not isinstance(translation, str):
            normalization_errors.append(f"{key}: translation 必须为字符串，收到 {type(translation).__name__}")
            translation = ""
        item["translation"] = translation
        item["word_count"] = len(item["original"].split())
        item["char_count"] = len(translation)
        for field in ("translation_notes", "back_refs", "terminology_used"):
            if not isinstance(item.get(field), list):
                if field in item:
                    normalization_changes.append({"what": f"{key}: {field} 类型非法，已置空数组", "why": "辅助字段，不影响核心译文"})
                item[field] = []
        item["translation_notes"] = [str(x) for x in item["translation_notes"]]

        def _valid_entry(field, entry):
            if field == "back_refs":
                return (isinstance(entry.get("original"), str) and isinstance(entry.get("translated"), str)
                        and entry.get("type") in ("citation", "figure", "table", "equation"))
            return (isinstance(entry.get("term_en"), str) and isinstance(entry.get("term_zh"), str)
                    and isinstance(entry.get("in_glossary"), bool))

        for field in ("back_refs", "terminology_used"):
            kept = [x for x in item[field] if isinstance(x, dict) and _valid_entry(field, x)]
            if len(kept) != len(item[field]):
                normalization_changes.append({"what": f"{key}: {field} 含空/不完整条目，已过滤", "why": "辅助字段，避免 result 与 Schema 不符"})
            item[field] = kept
        uncertainty = normalize_uncertainty(item.get("uncertainty", "低"))
        if uncertainty not in ("低", "中", "高"):
            normalization_changes.append({"what": f"{key}: uncertainty={uncertainty!r} 非法，已置高", "why": "保守标注"})
            uncertainty = "高"
        item["uncertainty"] = uncertainty
        item["uncertainty_reason"] = str(item.get("uncertainty_reason") or "")
        item["source_locator"] = {"para_id": key, "page": source.get("page"),
                                  "column": source.get("column"), "section": source.get("section", "")}
        normalized.append(item)

    changes = as_list(work_load("changes.json", []), ("changes",))
    changes = [x for x in changes if isinstance(x, dict)] + normalization_changes
    coverage = coverage_check(paragraphs, normalized)
    errors = ([f"缺少数据中间文件: {name}" for name in missing_data]
              + load_errors + normalization_errors + list(document.get("errors", [])) + verify_errors)
    notes = [f"未运行核验文件（可选步骤，不影响译文覆盖判定）: {name}" for name in missing_verification]
    if coverage["duplicates"]:
        errors.append(f"重复段号: {coverage['duplicates']}")
    if coverage["original_mismatch"]:
        errors.append(f"译文 original 与源段不一致: {coverage['original_mismatch']}")
    if coverage["out_of_order"]:
        errors.append("译文段号顺序与源文不一致")
    selected_count = len(coverage["selected_ids"])
    translated_count = coverage["translated_count"]
    hard_data_gap = (translated_count < selected_count or coverage["missing"] or coverage["extra"]
                     or coverage["duplicates"] or coverage["empty"] or coverage["original_mismatch"]
                     or coverage["out_of_order"]
                     or verification.get("summary", {}).get("fail_count", 0) > 0)
    if not selected_count or translated_count == 0:
        status = "failed"
    elif hard_data_gap or errors:
        status = "partial"
    else:
        status = "success"

    uncertainty = []
    for item in normalized:
        if item["uncertainty"] in ("中", "高"):
            uncertainty.append({"para_id": item.get("para_id"), "item": "translation",
                                "note": item.get("uncertainty_reason") or "译文存在不确定性"})
    for warning in document.get("warnings", []):
        uncertainty.append({"para_id": None, "item": "source", "note": warning})

    source_info = document.get("source", {})
    sources = [{"type": source_info.get("kind") or "unknown",
                "path": source_info.get("path") or document.get("identifier", "unknown"),
                "locator": {"page_count": source_info.get("page_count", 0),
                            "target_range": document.get("target_range", "全文")},
                "note": f"backend={source_info.get('backend')}; ocr={source_info.get('ocr')}"}]
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or document.get("case_id") or "unknown"),
        "status": status,
        "summary": {"total_paragraphs": selected_count, "translated_paragraphs": translated_count,
                    "terminology_count": len(glossary), "verification_issues": int(issue_count),
                    "uncertainty_count": len(uncertainty)},
        "glossary": glossary,
        "bilingual_paragraphs": normalized,
        "verification_report": verification,
        "terminology_consistency_check": consistency,
        "sources": sources,
        "uncertainty": uncertainty,
        "changes": changes,
        "error_log": errors + notes,
        "coverage": {key: value for key, value in coverage.items() if key != "selected_ids"},
    }
    contract_errors = apply_output_contract(result, case)
    result["error_log"].extend(contract_errors)
    if contract_errors and result["status"] == "success":
        result["status"] = "partial"
    validate_result(result)
    with open(OUTPUT_DIR / "result.json", "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=1)

    def _verif_ok(s):
        return s in ("pass", "consistent")

    lines = [f"# 双语对照 — {result['case_id']}", "",
             f"状态：{status}　覆盖：{translated_count}/{selected_count}　术语：{len(glossary)} 项", ""]

    # 术语表
    if glossary:
        lines.append("## 术语表")
        lines.append("")
        lines.append("| 英文 | 中文 | 类别 | 缩写 |")
        lines.append("|---|---|---|---|")
        for g in glossary:
            lines.append(f"| {g.get('term_en', '')} | {g.get('term_zh', '')} | {g.get('category', '')} | {g.get('abbreviation') or ''} |")
        lines.append("")

    # 核验报告摘要
    vsum = verification.get("summary", {}) or {}
    lines.append("## 核验报告")
    lines.append("")
    lines.append(f"共 {vsum.get('total_checks', 0)} 项检查：通过 {vsum.get('pass_count', 0)}，警告 {vsum.get('warning_count', 0)}，失败 {vsum.get('fail_count', 0)}。")
    for group in ("numbers_units", "formulas_equations", "citations", "figure_table_refs", "negation_conditions", "terminology_check"):
        for e in verification.get(group, []) or []:
            if isinstance(e, dict) and not _verif_ok(e.get("status")):
                detail = e.get("note") or e.get("original") or e.get("translated") or e.get("original_id") or ""
                lines.append(f"- [{group}] {e.get('para_id', '')}：{detail}")
    for rv in verification.get("human_review_list", []) or []:
        lines.append(f"- [需人工复核] {rv}")
    lines.append("")

    # 双语对照
    lines.append("## 双语对照")
    lines.append("")
    for item in normalized:
        locator = item["source_locator"]
        lines.extend([f"### {item.get('para_id')} · {item.get('section')}",
                      f"定位：page={locator.get('page')}, column={locator.get('column')}",
                      f"**原文**：{item.get('original', '')}", "",
                      f"**译文**：{item.get('translation', '')}", ""])
        if item.get("translation_notes"):
            lines.append("译法：\n- " + "\n- ".join(item["translation_notes"]))
        if item.get("uncertainty") in ("中", "高"):
            lines.append(f"不确定性：{item.get('uncertainty')} — {item.get('uncertainty_reason') or ''}")
        lines.append("")
    (OUTPUT_DIR / "bilingual.md").write_text("\n".join(lines), encoding="utf-8")
    log(f"assembled status={status}, coverage={translated_count}/{selected_count} -> {OUTPUT_DIR}/result.json")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extract", help="从 PDF 抽取文本并打印")
    parser.add_argument("--assemble", action="store_true", help="组装 result.json 与 bilingual.md")
    args = parser.parse_args()
    try:
        if args.extract:
            data = read_pdf(Path(args.extract))
            for block in data["blocks"]:
                print(f"\n[page {block['page']} | {block['column']}]\n{block['text']}")
            if not data["blocks"]:
                raise SourceError("PDF 无可用文本层：" + "；".join(data["errors"]))
        elif args.assemble:
            assemble()
        else:
            discover_and_segment()
    except (SourceError, ValueError, OSError, json.JSONDecodeError) as exc:
        log(f"ERROR: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
