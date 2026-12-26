#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""suggest_config.py — 按数据表头 + 数据字典/工单文本推断字段级清洗规则。

用法:
    python suggest_config.py data.csv [--dictionary dict.md] [--case-id mycase] [--out config_suggested.py]
    python suggest_config.py --case-dir /input [--out auto_config.json]

输出 CONFIG 草稿，每条规则附 basis（含字典行号/文件名），便于人工核对；
未能推断的项保持保守默认并标 TODO。--case-dir 模式会扫描 case.json、数据表（CSV/TSV/XLSX/SQLite）、
字典/工单文本，推断字段规则、跨表主键对齐与单位统一；可直接传给 run_cleaning.py --auto 运行。
"""
import argparse
import copy
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

UNIT_RE = re.compile(
    r"(?<![A-Za-z_])(mg/L|μg/mL|µg/mL|ug/mL|ng/mL|g/L|mg/kg|μg/kg|µg/kg|μmol/L|µmol/L|umol/L|mmol/L|mol/L|"
    r"nmol/L|ppm|ppb|μM|µM|uM|mM|nm|μm|µm|um|mm|cm|mL|μL|µL|uL|L|mg|μg|µg|ug|g|kg|%|°C|℃)(?![A-Za-z_])")
COL_LIST_LINE_RE = re.compile(
    r"(?:columns?|column\s+names?|required\s+columns?|字段(?:名)?|列(?:名)?|包含(?:以下)?(?:列|字段)|输出列)\s*[:：]",
    re.I)
RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|~|～|到|至)\s*(\d+(?:\.\d+)?)")
CONVERT_RE = re.compile(r"(?:换算为|换算成|转换为|转成|convert(?:ed)?\s+to)\s*[:：]?\s*([A-Za-zμµ%/°℃]+(?:\s*/\s*[A-Za-z]+)?)")
MISSING_TOKENS = ["-9999", "-999", "<LOD", "<LOQ", "<DL", "N/A", "NA", "NULL", "null", "None", "ND", "未检出", "低于检出限", "BDL"]
MISSING_HEAD_RE = re.compile(
    r"(缺失码|缺失值|缺失标记|缺失编码|missing\s+codes?|missing\s+values?|null\s+codes?)", re.I)


def _dictionary_label(col, ln):
    """从字典定义行 `col: 中文标签；...` 提取短标签（用于工单语义列别名）。"""
    pat = rf"^\s*[-*]?\s*[`'\"“”]?{re.escape(str(col))}[`'\"“”]?\s*[:：]\s*(.+)"
    m = re.match(pat, ln, re.I)
    if not m:
        return None
    rest = m.group(1).strip()
    seg = re.split(r"[；;，,。.(（]", rest)[0].strip().strip("`'\"“”")
    if not seg or len(seg) > 24 or seg.lower() == str(col).lower():
        return None
    if any(w in seg for w in ("单位", "范围", "QC", "换算", "缺失", "说明", "注释")):
        return None
    return seg


def extract_missing_codes(sources, existing=None):
    """从字典/工单"缺失码/缺失值/missing codes"行动态提取自定义缺失码（保守过滤说明词）。"""
    out = []
    existing = set(existing or [])
    stop = {"etc", "等", "等等", "such", "as", "包括", "如", "例如", "missing", "code", "codes",
            "value", "values", "null", "nan", "记录为", "统一记为"}
    for label, lines in sources or []:
        for raw in lines or []:
            ln = str(raw)
            if not MISSING_HEAD_RE.search(ln):
                continue
            m = re.search(r"[:：]\s*(.+)$", ln)
            rest = m.group(1) if m else MISSING_HEAD_RE.split(ln, maxsplit=1)[-1]
            rest = re.split(r"[。\n]", rest)[0]
            rest = re.sub(r"[（(][^）)]*[）)]", " ", rest)
            parts = re.split(r"[,，、;；|\t]+|\s{2,}", rest)
            expanded = []
            for p in parts:
                p = p.strip()
                if not p:
                    continue
                if " " in p and not re.search(r"[\u4e00-\u9fff]", p):
                    expanded.extend(p.split())
                else:
                    expanded.append(p)
            for tok in expanded:
                t = tok.strip().strip("`'\"“”‘’[]{}").strip()
                t = t.strip("。；;，,.")
                if not t or len(t) > 16:
                    continue
                low = t.lower()
                if low in stop or t in stop or t in existing or t in out:
                    continue
                if re.search(r"[\u4e00-\u9fff]", t):
                    if len(t) > 3:
                        continue
                    if any(w in t for w in ("包括", "例如", "以及", "统一", "记为", "默认", "详见", "参见", "见表")):
                        continue
                ok = (re.match(r"^[<>]?=?-?\d+(?:\.\d+)?$", t) or
                      re.match(r"^[A-Za-z<>][A-Za-z0-9_.<>=-]{0,11}$", t) or
                      t in ("—", "–", "-", "--", "/", "?", "*", "#", ".", "—") or
                      (re.search(r"[\u4e00-\u9fff]", t) and len(t) <= 3))
                if ok:
                    out.append(t)
    return out


def extract_workorder_rules(sources, numeric_fields, table_names):
    """解析工单中的明确规则：异常值决策、去重保留策略、跨表优先级。"""
    rules = {"outlier": {}, "dedupe_keep": None, "dedupe_basis": "", "priority_tables": []}
    numeric_fields = [str(x) for x in (numeric_fields or [])]
    for label, lines in sources or []:
        for idx, raw in enumerate(lines or [], 1):
            line = str(raw).strip()
            if not line:
                continue
            basis = f"{label}:L{idx}: {line[:160]}"
            if any(w in line.lower() for w in ("异常", "离群", "outlier", "winsor", "盖帽", "截尾", "缩尾", "clip")):
                neg = re.search(
                    r"(只|仅)\s*标记|仅\s*flag|flag\s*only|only\s+flag|不删除|不剔除|不盖帽|不缩尾|不修改|不处理|"
                    r"do\s+not\s+(delete|remove|clip|winsor)|not\s+(delete|remove|clip)", line, re.I)
                if not neg:
                    dec = None
                    if re.search(r"(盖帽|截尾|缩尾|winsor\w*|clip|capping)", line, re.I):
                        dec = "winsorize"
                    elif re.search(r"(删除|剔除|丢弃|移除|去除|drop|remove|delete|exclude)", line, re.I):
                        dec = "drop"
                    if dec in ("drop", "winsorize"):
                        targets = []
                        for fn in numeric_fields:
                            if re.search(rf"(?<![\w]){re.escape(fn)}(?![\w])", line, re.I):
                                targets.append(fn)
                        targets = targets or list(numeric_fields)
                        for fn in targets:
                            rules["outlier"][fn] = {"decision": dec, "basis": basis}
            if re.search(r"(去重|重复|duplicate|dedup|unique|主键)", line, re.I):
                if re.search(r"(保留|keep|留存)[^。\n]{0,16}(最后|末条|末行|最后一条|last|后出现)|"
                             r"(最后|末条|末行|last)[^。\n]{0,12}(记录|行|一条|record|row)", line, re.I):
                    rules["dedupe_keep"] = "last"
                    rules["dedupe_basis"] = basis
                elif re.search(r"(保留|keep|留存)[^。\n]{0,16}(第一|首条|首行|最先|先出现|first)|"
                               r"(第一|首条|首行|first)[^。\n]{0,12}(记录|行|一条|record|row)", line, re.I):
                    rules["dedupe_keep"] = "first"
                    rules["dedupe_basis"] = basis
                elif re.search(r"(最完整|most_complete)", line, re.I):
                    rules["dedupe_keep"] = "most_complete"
                    rules["dedupe_basis"] = basis
            if re.search(r"(优先|priority|prefer|以.*为准)", line, re.I):
                mentioned = []
                for t in sorted([str(x) for x in (table_names or [])], key=len, reverse=True):
                    if t and re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", line):
                        if t not in mentioned:
                            mentioned.append(t)
                if len(mentioned) >= 2:
                    mentioned.sort(key=lambda t: line.find(t))
                    rules["priority_tables"] = mentioned
                    rules["priority_basis"] = basis
                elif len(mentioned) == 1:
                    only = mentioned[0]
                    rest = [str(x) for x in (table_names or []) if str(x) != only]
                    rules["priority_tables"] = [only] + rest
                    rules["priority_basis"] = basis
    return rules
DATA_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
TEXT_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml"}
IGNORE_DIRS = {"_auto_work", "__pycache__", ".git", "out", "output", "charts"}


def _norm_num(s: str):
    s = (s or "").strip().replace("\u00a0", "").translate(
        {ord(c): ord(d) for c, d in zip("０１２３４５６７８９．＋－", "0123456789.+-")})
    if s == "":
        return None
    s = s.replace(",", "")
    try:
        float(s)
        return s
    except ValueError:
        return None


def infer_kind(col: str, values):
    low = col.lower()
    if any(k in low for k in ("id", "编号", "sample", "样品", "code")):
        return "id"
    if any(k in low for k in ("date", "time", "日期", "时间")):
        return "date"
    nonempty = [v for v in values if str(v).strip() != ""]
    if nonempty:
        numeric = sum(1 for v in nonempty if _norm_num(v) is not None)
        if numeric / len(nonempty) >= 0.6:
            return "number"
    return "text"


def parse_dictionary(path: Path):
    if not path:
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def suggest_fields(header, data, dict_sources, single_source_label=False, table_hint=None):
    """核心推断：header + 前若干行 + [(filename, lines)] -> (fields, warnings)。

    table_hint: 当前表名/文件名；若字典命中行的上下文（所在小节标题/文件路径）含该提示，
    该行优先作为单位/范围/换算依据（支持多表同名字段各自单位不同）。
    """
    fields, warnings = {}, []
    hint_variants = []
    if table_hint:
        hint_variants = [str(table_hint).lower(), str(table_hint).lower().replace("_", " ")]
    for ci, col in enumerate(header):
        vals = [r[ci] if ci < len(r) else "" for r in data]
        kind = infer_kind(col, vals)
        hit_lines = []
        col_re = re.compile(rf"(?<![\w]){re.escape(col)}(?![\w])", re.I) if col else None
        for fname, lines in dict_sources:
            for i, ln in enumerate(lines):
                if not col or COL_LIST_LINE_RE.search(ln):
                    continue
                if col_re.search(ln):
                    label = f"L{i + 1}" if single_source_label or not fname else f"{fname}:L{i + 1}"
                    ctx = " ".join(lines[max(0, i - 6):i + 1]).lower()
                    prio = 0 if (hint_variants and (
                        any(h in ctx for h in hint_variants) or any(h in fname.lower() for h in hint_variants))) else 1
                    hit_lines.append((prio, i + 1, ln.strip(), label, fname))
        hit_lines.sort(key=lambda x: (x[0], x[1]))
        # 字典线索升级：高缺失率列可能数值占比不足阈值，但字典明确给出单位/QC范围/换算目标 → 判为 number
        if kind == "text" and hit_lines:
            for _, _, ln, _, _ in hit_lines:
                if (UNIT_RE.search(ln.replace(col, " ")) or RANGE_RE.search(ln)
                        or CONVERT_RE.search(ln)):
                    kind = "number"
                    break
        basis_lines = [f"{lab}: {ln[:120]}" for _, _, ln, lab, _ in hit_lines[:12]]
        aliases = []
        for _, _, ln, _, _ in hit_lines:
            lb = _dictionary_label(col, ln)
            if lb and lb not in aliases:
                aliases.append(lb)
                if lb.endswith("浓度") and len(lb) > 2:
                    short = lb[-2:]
                    if short not in aliases:
                        aliases.append(short)
        fc = {"kind": kind}
        if kind == "id":
            fc["id_field"] = True
        if kind == "number":
            fc["unit"] = ""
            unit_found = rng_found = conv_found = None
            for prio, n, ln, lab, fname in hit_lines:
                if unit_found is None:
                    ln_for_unit = ln.replace(col, " ")
                    m = UNIT_RE.search(ln_for_unit)
                    if m:
                        unit_found = (m.group(1), lab, ln[:120])
                if rng_found is None:
                    m = RANGE_RE.search(ln)
                    if m:
                        rng_found = (m.group(1), m.group(2), lab, ln[:120])
                if conv_found is None:
                    m = CONVERT_RE.search(ln)
                    if m:
                        conv_found = (m.group(1).replace(" ", ""), lab, ln[:120])
            if unit_found:
                try:
                    import units as _units
                    fc["unit"] = _units.canonical_unit(unit_found[0])
                except Exception:
                    fc["unit"] = unit_found[0]
                basis_lines.append(f"{unit_found[1]}(unit): {unit_found[2]}")
            else:
                fc["unit"] = "unknown"
            if rng_found:
                fc["qc_min"] = rng_found[0]
                fc["qc_max"] = rng_found[1]
                basis_lines.append(f"{rng_found[2]}(range): {rng_found[3]}")
            if conv_found:
                fc["convert_to"] = {"unit": conv_found[0], "factor": "1"}
                basis_lines.append(f"{conv_found[1]}(convert_to): {conv_found[2]}  # TODO 人工核对因子/方向")
            fc["outliers"] = {"methods": ["bounds", "iqr", "mad"], "decision": "flag"}
        fc["basis"] = " | ".join(basis_lines) if basis_lines else "未在字典中找到该列，按表头启发式推断（TODO 人工核对）"
        if aliases:
            fc["aliases"] = aliases
        if not basis_lines:
            warnings.append(f"列 {col} 未在字典中找到对应行")
        fields[col] = fc
    return fields, warnings


def suggest(csv_path: Path, dict_path: Path = None, case_id: str = None):
    with open(csv_path, newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError("CSV 为空")
    header = [h.strip() for h in rows[0]]
    data = rows[1:51]
    lines = parse_dictionary(dict_path)
    sources = [(dict_path.name, lines)] if dict_path else [("", [])]
    fields, warnings = suggest_fields(header, data, sources, single_source_label=True)
    missing = [""]
    if dict_path and dict_path.exists():
        text = "\n".join(lines)
        for tok in MISSING_TOKENS:
            if tok in text and tok not in missing:
                missing.append(tok)
        for tok in extract_missing_codes([(dict_path.name, lines)], missing):
            if tok not in missing:
                missing.append(tok)
    cfg = {
        "case_id": case_id or csv_path.stem,
        "inputs": [{"path": csv_path.name, "kind": "csv", "encoding": "auto", "sep": "auto",
                    "name": csv_path.stem}],
        "missing_codes": missing,
        "fields": fields,
        "workorder": [{"step": 1, "action": "TODO 按清洗工单逐条填写", "basis": "工单"}],
    }
    return cfg, warnings


def render_config(cfg: dict) -> str:
    return ("# -*- coding: utf-8 -*-\n"
            "# 由 suggest_config.py 自动生成的 CONFIG 草稿（仅供人工核对，不直接作为最终配置）\n"
            "import json as _json\n\n"
            "CONFIG = _json.loads(r'''\n" + json.dumps(cfg, ensure_ascii=False, indent=2) + "\n''')\n")


# ============================================================ v3: --case-dir 自动推断

def _rel_posix(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except Exception:
        return str(path)


def discover_case_files(case_dir: Path):
    """发现 case 目录下的数据文件与文本（字典/工单），跳过输出/工作目录。"""
    case_dir = Path(case_dir)
    data_files, text_files = [], []
    for p in sorted(case_dir.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = set(p.relative_to(case_dir).parts[:-1])
        if rel_parts & IGNORE_DIRS:
            continue
        name = p.name.lower()
        if name.startswith("cleaned_") or name in (
                "result.json", "report_metrics.json", "report_reconciliation.json",
                "evidence_manifest.json", "run_manifest.json", "output_contract_check.json",
                "cross_table_report.json", "rules.csv", "change_log.csv", "dropped.csv",
                "outliers.csv", "conflicts.csv", "quality_issues.csv", "quality_report.md"):
            continue
        suf = p.suffix.lower()
        if suf in DATA_SUFFIXES:
            data_files.append(p)
        elif suf in TEXT_SUFFIXES:
            if name == "case.json":
                continue
            text_files.append(p)
    case_json = case_dir / "case.json"
    return (case_json if case_json.exists() else None), data_files, text_files


def _preview_csv(path: Path):
    try:
        import run_cleaning as rc
        enc, _ = rc.detect_encoding(path)
        sep, _ = rc.sniff_sep(path, enc) if path.suffix.lower() != ".tsv" else ("\t", "tsv")
    except Exception:
        enc, sep = "utf-8", ("\t" if path.suffix.lower() == ".tsv" else ",")
    with open(path, newline="", encoding=enc, errors="replace") as f:
        rows = list(csv.reader(f))
    if not rows:
        return None
    header = [str(h).strip() for h in rows[0]]
    data = rows[1:51]
    return header, data, {"path": path.name, "kind": ("tsv" if path.suffix.lower() == ".tsv" else "csv"),
                          "encoding": "auto", "sep": "auto", "name": path.stem}


def _preview_sqlite(path: Path):
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        tabs = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        if not tabs:
            return None
        t = tabs[0]
        cur = conn.execute(f'SELECT * FROM "{t}" LIMIT 50')
        header = [d[0] for d in cur.description]
        data = [[("" if v is None else str(v)) for v in row] for row in cur.fetchall()]
    finally:
        conn.close()
    return header, data, {"path": path.name, "kind": "sqlite",
                          "query": f'SELECT * FROM "{t}"', "name": path.stem}


def _safe_table_name(raw, fallback):
    s = unicodedata.normalize("NFKC", str(raw or "")).strip()
    s = re.sub(r"[^\w.-]+", "_", s, flags=re.UNICODE).strip("._-")
    if not s:
        s = fallback
    return s[:48]


def _preview_xlsx_sheets(path: Path):
    """读取 XLSX 全部非空 sheet，返回 [(header, data, spec), ...]；多 sheet 时逐 sheet 建表。"""
    try:
        import pandas as pd
    except Exception:
        return []
    try:
        sheets = pd.read_excel(path, dtype=object, sheet_name=None,
                               engine="openpyxl" if path.suffix.lower() == ".xlsx" else None)
    except Exception:
        return []
    if not isinstance(sheets, dict):
        sheets = {0: sheets}
    names = list(sheets.keys())
    multi = len(names) > 1
    infos = []
    for idx, (sname, raw) in enumerate(sheets.items()):
        if raw is None or len(raw.columns) == 0 or len(raw) == 0:
            continue
        header = [str(c).strip() for c in raw.columns]
        data = []
        for _, r in raw.head(50).iterrows():
            data.append(["" if (v is None or (isinstance(v, float) and v != v)) else str(v) for v in r.tolist()])
        spec = {"path": path.name, "kind": path.suffix.lower().lstrip("."),
                "sheet": sname, "sheet_index": idx}
        if multi:
            spec["name"] = _safe_table_name(sname, f"{path.stem}_{idx + 1}")
        else:
            spec["name"] = path.stem
        infos.append((header, data, spec))
    return infos


def _pick_case_id(cj, default):
    if isinstance(cj, dict):
        for k in ("case_id", "caseId", "caseID", "id", "name"):
            v = cj.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v).strip()
    return default


def _case_json_dict_lines(cj):
    """若 case.json 内嵌 dictionary/workorder 等文本，抽取为字典行（带键名上下文）。"""
    out = []

    def walk(obj, keypath=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if kl in ("output_contract", "outputs", "required_outputs"):
                    continue
                walk(v, f"{keypath}.{k}" if keypath else str(k))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, f"{keypath}[{i}]")
        elif isinstance(obj, str):
            kp = keypath.lower()
            if any(w in kp for w in ("dict", "workorder", "instruction", "rule", "schema", "desc", "note", "字典", "工单")):
                for ln in obj.splitlines():
                    if ln.strip():
                        out.append(f"[{keypath}] {ln.strip()}")

    walk(cj)
    return out


def suggest_from_case_dir(case_dir: Path):
    """扫描 case 目录并返回可直接运行的 CONFIG 字典（含 table_fields / cross_table / case_json）。"""
    try:
        from decimal import Decimal
        import units as unit_mod
    except Exception:
        unit_mod = None
    case_dir = Path(case_dir).resolve()
    case_json_path, data_files, text_files = discover_case_files(case_dir)
    case_json, case_id = {}, case_dir.name
    if case_json_path:
        try:
            case_json = json.loads(case_json_path.read_text(encoding="utf-8-sig"))
            case_id = _pick_case_id(case_json, case_id)
        except Exception:
            pass

    dict_sources = []
    wo_sources = []
    for p in text_files:
        try:
            all_lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except Exception:
            continue
        rel = _rel_posix(p, case_dir)
        dict_sources.append((rel, all_lines[:400]))
        if all_lines and p.name.lower() != "task.md":
            wo_sources.append((rel, all_lines[:1200]))
    if isinstance(case_json, dict):
        embedded = _case_json_dict_lines(case_json)
        if embedded:
            dict_sources.append(("case.json", embedded))
            wo_sources.append(("case.json", embedded))

    previews = []
    for p in data_files:
        suf = p.suffix.lower()
        infos = []
        try:
            if suf in (".csv", ".tsv"):
                info = _preview_csv(p)
                infos = [info] if info else []
            elif suf in (".db", ".sqlite", ".sqlite3"):
                info = _preview_sqlite(p)
                infos = [info] if info else []
            else:
                infos = _preview_xlsx_sheets(p)
        except Exception:
            infos = []
        for info in infos:
            header, data, spec = info
            spec["path"] = _rel_posix(p, case_dir)
            if not spec.get("name"):
                spec["name"] = p.stem
            previews.append((spec, header, data))

    if not previews:
        return {"case_id": case_id, "inputs": [], "fields": {},
                "workorder": [{"step": 1, "action": "未发现可用数据表", "basis": "auto"}]}

    all_fields, table_fields, headers = {}, {}, {}
    used_names = set()
    for spec, header, data in previews:
        tname = spec["name"]
        base_name, n = tname, 1
        while tname in used_names:
            n += 1
            tname = f"{base_name}_{n}"
        spec["name"] = tname
        used_names.add(tname)
        headers[tname] = list(header)
        t_fields, _ = suggest_fields(header, data, dict_sources, table_hint=tname)
        table_fields[tname] = {}
        for fn, fc in t_fields.items():
            if fn not in all_fields:
                all_fields[fn] = copy.deepcopy(fc)
            else:
                diff = {k: v for k, v in fc.items() if all_fields[fn].get(k) != v}
                if diff:
                    table_fields[tname][fn] = diff

    tables = [spec["name"] for spec, _, _ in previews]

    # 工单明确规则提取（异常值决策/去重保留/跨表优先级）
    numeric_fields = sorted({fn for fn, fc in all_fields.items()
                             if isinstance(fc, dict) and fc.get("kind") == "number" and
                             any(fn in headers[t] for t in tables)})
    rule_info = extract_workorder_rules(wo_sources, numeric_fields, tables)
    for fn, rule in rule_info["outlier"].items():
        fc = all_fields.get(fn)
        if not isinstance(fc, dict):
            continue
        o = dict(fc.get("outliers") or {"methods": ["bounds", "iqr", "mad"], "decision": "flag"})
        o["decision"] = rule["decision"]
        o["basis_authorization"] = rule["basis"]
        fc["outliers"] = o
        fc["basis"] = (str(fc.get("basis", "")) +
                       f" | auto 工单规则(outliers={rule['decision']}): {rule['basis']}").strip(" |")
        for t in tables:
            tf = table_fields.get(t, {}).get(fn)
            if isinstance(tf, dict) and isinstance(tf.get("outliers"), dict):
                tf["outliers"]["decision"] = rule["decision"]
                tf["outliers"]["basis_authorization"] = rule["basis"]

    def effective_fields(tname):
        merged = {fn: (dict(fc) if isinstance(fc, dict) else fc) for fn, fc in all_fields.items()}
        ov = table_fields.get(tname, {})
        for fn, o in ov.items():
            if fn in merged and isinstance(merged[fn], dict) and isinstance(o, dict):
                m = dict(merged[fn])
                for k, v in o.items():
                    if k in ("convert_to", "outliers", "missing_types") and isinstance(v, dict) \
                            and isinstance(m.get(k), dict):
                        m[k] = {**m[k], **v}
                    else:
                        m[k] = v
                merged[fn] = m
            elif isinstance(o, dict):
                merged[fn] = dict(o)
        return merged

    # ---- 跨表单位统一：对多表共有数值字段选 canonical unit，缺 convert_to 的表补换算
    common_fields = [fn for fn in all_fields if sum(1 for t in tables if fn in headers[t]) >= 2]
    canonical_units = {}
    if unit_mod is not None:
        for fn in common_fields:
            effs = {t: effective_fields(t).get(fn, {}) for t in tables if fn in headers[t]}
            if any(e.get("kind") != "number" for e in effs.values()):
                continue
            known_units = []
            target = None
            for t, e in effs.items():
                conv = e.get("convert_to")
                if isinstance(conv, dict) and conv.get("unit"):
                    target = unit_mod.canonical_unit(conv["unit"])
                    break
            if target is None:
                for t, e in effs.items():
                    u = unit_mod.canonical_unit(e.get("unit", ""))
                    if u and str(u).strip().lower() not in ("", "unknown", "未知"):
                        target = u
                        break
            if not target:
                continue
            canonical_units[fn] = target
            for t, e in effs.items():
                if isinstance(e.get("convert_to"), dict):
                    continue
                u = unit_mod.canonical_unit(e.get("unit", ""))
                if not u or str(u).strip().lower() in ("", "unknown", "未知") or u == target:
                    continue
                factor = unit_mod.unit_conversion_factor(u, target)
                if factor is None:
                    continue
                tf = table_fields.setdefault(t, {})
                tf.setdefault(fn, {})
                tf[fn]["convert_to"] = {"unit": target, "factor": str(factor)}
                tf[fn]["basis"] = (str(e.get("basis", "")) +
                                   f" | auto 跨表单位统一: {u} -> {target} factor={factor}").strip(" |")

    # ---- 主键/去重推断：仅当多表共享同一 id 字段名
    id_sets = []
    for t in tables:
        ids = {fn for fn, fc in effective_fields(t).items()
               if fn in headers[t] and (fc.get("id_field") or fc.get("kind") == "id")}
        id_sets.append(ids)
    common_ids = sorted(set.intersection(*id_sets)) if id_sets else []
    dedupe = None
    if common_ids:
        dedupe = {
            "keys": [common_ids[0]],
            "key_norm": ["strip", "casefold", "fullwidth", "units"],
            "remove_chars": [" ", "-", "_"],
            "keep": "most_complete",
            "basis": "auto: 多表共享 id 字段，近似键规范化后成组去重（保留最完整行）",
        }
    if rule_info.get("dedupe_keep"):
        if dedupe:
            dedupe["keep"] = rule_info["dedupe_keep"]
            dedupe["basis"] = (str(dedupe.get("basis", "")) +
                               f" | 工单去重规则: {rule_info['dedupe_basis']}").strip(" |")
        else:
            id_keys = []
            for fn, fc in sorted(all_fields.items()):
                if not isinstance(fc, dict) or not (fc.get("id_field") or fc.get("kind") == "id"):
                    continue
                if all(fn in headers[t] for t in tables):
                    id_keys.append(fn)
            if id_keys:
                dedupe = {
                    "keys": [id_keys[0]],
                    "key_norm": ["strip", "casefold", "fullwidth", "units"],
                    "remove_chars": [" ", "-", "_"],
                    "keep": rule_info["dedupe_keep"],
                    "basis": f"auto: 工单去重规则: {rule_info['dedupe_basis']}",
                }

    # ---- 文本/字典缺失码
    full_text = []
    for _, lines in dict_sources:
        full_text.extend(lines)
    if case_json:
        full_text.append(json.dumps(case_json, ensure_ascii=False))
    text_all = "\n".join(full_text)
    missing = [""]
    for tok in MISSING_TOKENS:
        if tok in text_all and tok not in missing:
            missing.append(tok)
    for tok in extract_missing_codes(wo_sources, missing):
        if tok not in missing:
            missing.append(tok)

    tables = [spec["name"] for spec, _, _ in previews]
    common_keys = common_ids if len(tables) >= 2 else []
    cross_table = None
    if len(tables) >= 2 and common_keys:
        key = common_keys[0]
        compare_fields = [fn for fn in sorted(all_fields)
                          if fn != key and sum(1 for t in tables if fn in headers[t]) >= 2]
        cross_table = {
            "enabled": True,
            "keys": [key],
            "key_norm": ["strip", "casefold", "fullwidth", "units"],
            "remove_chars": [" ", "-", "_"],
            "canonical_units": canonical_units,
            "compare_fields": compare_fields,
            "basis": "auto: 多表共享主键字段，核对重叠字段一致性并输出合并主表",
        }
        if rule_info.get("priority_tables"):
            cross_table["priority_tables"] = list(rule_info["priority_tables"])
            cross_table["priority_basis"] = rule_info.get("priority_basis", "")

    cfg = {
        "case_id": case_id,
        "inputs": [spec for spec, _, _ in previews],
        "missing_codes": missing,
        "fields": all_fields,
        "workorder": [{
            "step": 1,
            "action": "auto: 单元格编码/文本修复 → 缺失分型（不填补）→ 数值解析/单位换算 → 日期 ISO 化 → 主键近似去重/冲突 → 异常三判据 flag → 统计 → 报告与对账",
            "basis": "case.json/字典/工单自动扫描（auto 模式默认保守：异常仅标记、不填补、不推断总体）",
        }],
        "charts": [],
        "auto_mode": True,
    }
    if dedupe:
        cfg["dedupe"] = dedupe
    if table_fields:
        cfg["table_fields"] = table_fields
    if cross_table:
        cfg["cross_table"] = cross_table
    if case_json_path:
        cfg["case_json"] = "case.json"
    # 工单输出契约：解析明确写出的交付文件名/列清单（仅当确实解析到文件时写入）
    if wo_sources:
        try:
            import workorder_spec
            wo_spec = workorder_spec.parse_workorder_outputs(wo_sources)
            input_names = {p.name.lower() for p in data_files} | {"case.json", "task.md"}
            if wo_spec.get("files"):
                wo_spec["files"] = [f for f in wo_spec["files"]
                                    if str(f.get("file", "")).lower() not in input_names]
            if wo_spec.get("files"):
                cfg["workorder_spec"] = wo_spec
        except Exception:
            pass
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description="按数据字典推断字段级清洗规则 / case 目录自动配置 (v3)")
    ap.add_argument("csv", nargs="?", help="数据表 CSV 路径")
    ap.add_argument("--dictionary", default=None, help="数据字典文本/markdown 路径")
    ap.add_argument("--case-dir", default=None, help="case 目录（自动扫描 case.json/字典/工单/数据表）")
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--out", default=None, help="输出 CONFIG 草稿/JSON 路径（默认打印到 stdout）")
    args = ap.parse_args(argv)
    if args.case_dir:
        cfg = suggest_from_case_dir(Path(args.case_dir))
        text = json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"written: {args.out}")
        else:
            print(text)
        return 0
    if not args.csv:
        ap.error("需要 csv 路径或 --case-dir")
    cfg, warnings = suggest(Path(args.csv), Path(args.dictionary) if args.dictionary else None, args.case_id)
    text = render_config(cfg)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"written: {args.out}")
    else:
        print(text)
    for w in warnings:
        print("WARN: " + w, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
