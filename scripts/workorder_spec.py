#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workorder_spec.py — 解析清洗工单/任务文本中的交付文件与列要求，并生成工单指定别名文件（纯标准库）。

设计原则：
- 只解析工单中明确写出的文件名/列名（输出、交付、保存、生成等语境或"输出/交付"小节）；
- 指定文件若是核心产物（result.json/quality_report.md 等）则直接确认 already_present；
- 指定 cleaned 文件名按表名/单表/merged_master 映射复制；列清单能全部匹配时按列视图输出，
  部分匹配时回退整表并记录缺失列；无法确定映射时记 unresolved，不臆造内容。
"""
import csv
import json
import re
import shutil
import unicodedata
from pathlib import Path

FILENAME_SUFFIX = (".csv", ".tsv", ".json", ".md", ".txt", ".xlsx")
BACKTICK_FILE_RE = re.compile(r"`([^`\n]{1,160}?\.(?:csv|tsv|json|md|txt|xlsx))`", re.I)
BARE_FILE_RE = re.compile(
    r"(?<![\w/\\])((?:[A-Za-z0-9_.\-]+/)*[A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff.\-]{0,80}"
    r"\.(?:csv|tsv|json|md|txt|xlsx))(?![\w])", re.I)
OUT_VERB_RE = re.compile(
    r"(输出|生成|交付|保存|写入|导出|提交|命名|output|deliver|save|write|export|produce|create|filename|file\s*name)",
    re.I)
OUT_HEAD_RE = re.compile(r"^\s*#{1,6}.*(输出|交付|交付物|输出物|output|deliverable)", re.I)
ANY_HEAD_RE = re.compile(r"^\s*#{1,6}\s")
COL_RE = re.compile(
    r"(?:columns?|column\s+names?|required\s+columns?|字段(?:名)?|列(?:名)?|包含(?:以下)?(?:列|字段))\s*[:：]\s*(.+)",
    re.I)
COL_SECTION_HEAD_RE = re.compile(
    r"^\s*#{1,6}.*(?:输出列|输出字段|需要(?:的)?列|必选列|列清单|required\s+columns?|output\s+columns?|columns?)",
    re.I)
COL_SECTION_LINE_RE = re.compile(
    r"^\s*[-*+•]?\s*(?:输出列|输出字段|需要列|必选列|required\s+columns?|output\s+columns?|columns?)\s*[:：]\s*$",
    re.I)
BULLET_LINE_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)、])\s+(.+?)\s*$")
INPUT_LIKE = {
    "case.json", "task.md", "skill.md", "readme.md", "readme_en.md", "dictionary.md",
    "data_dictionary.md", "workorder.md", "config.py", "config_example.py",
    "github_url.txt", "submission.md", "license", "license.md", "requirements.txt",
}
CORE_FILES = {
    "result.json", "quality_report.md", "report_metrics.json", "report_reconciliation.json",
    "evidence_manifest.json", "rules.csv", "change_log.csv", "dropped.csv", "outliers.csv",
    "conflicts.csv", "quality_issues.csv", "cross_table_report.json", "cross_table_conflicts.csv",
    "merged_master.csv", "run_manifest.json", "run_log.txt", "output_contract_check.json",
}
# 主流程必然生成、但可能在工单应用时尚未写出的核心文件
PLANNED_CORE = {
    "result.json", "evidence_manifest.json", "run_manifest.json", "run_log.txt", "workorder_spec.json",
}
_COL_STOP = {
    "and", "or", "et", "al", "etc", "required", "optional", "columns", "fields", "column", "field",
    "等", "和", "及", "与", "以及", "包含", "包括", "必须", "可选", "列", "字段", "列名", "字段名",
}


def _norm_file(raw):
    """把工单中的相对路径规范为输出目录下路径；输入文件/非法路径返回 None。"""
    if not isinstance(raw, str):
        return None
    s = unicodedata.normalize("NFKC", raw).strip()
    s = s.strip("`'\"“”‘’()[]{}<>.,;。；，")
    s = s.replace("\\", "/")
    low = s.lower()
    if low.startswith("/input/") or low.startswith("input/"):
        return None
    if s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        return None
    parts = [p.strip() for p in s.split("/") if p.strip() not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    name = parts[-1]
    if not name or len(name) > 120:
        return None
    if not name.lower().endswith(FILENAME_SUFFIX):
        return None
    if name.lower() in INPUT_LIKE:
        return None
    for p in parts:
        if len(p) > 120 or re.search(r"[\x00-\x1f\x7f<>:\"|?*]", p):
            return None
    return "/".join(parts)


def build_field_aliases(fields, table_fields=None):
    """由字段配置（字段名、字典标签 aliases、单位/convert_to）构建归一化列别名候选。

    返回 {规范键: [源表头候选列名, ...]}；具体表头是否存在由调用方在投影时筛选。
    """
    aliases = {}
    owners = {}

    def _add(fname, key, cands):
        nk = _norm_col(key)
        if not nk:
            return
        if nk in owners and owners[nk] != fname:
            owners[nk] = None  # 多字段同名别名：歧义，最后不注册
            return
        owners[nk] = fname
        arr = aliases.setdefault(nk, [])
        for c in cands:
            if c and c not in arr:
                arr.append(c)

    def _units_of(fc):
        out = []
        conv = fc.get("convert_to")
        if isinstance(conv, dict) and conv.get("unit"):
            out.append(str(conv["unit"]))
        u = fc.get("unit")
        if u and str(u).strip().lower() not in ("", "unknown", "未知"):
            out.append(str(u))
        try:
            import units as _units  # 可选：补规范写法
            for x in list(out):
                cu = _units.canonical_unit(x)
                if cu and cu not in out:
                    out.append(cu)
        except Exception:
            pass
        return [u for u in out if u and u not in ("unknown", "未知")]

    for fname, fc in (fields or {}).items():
        if not isinstance(fc, dict):
            continue
        labels = [fname] + [str(x) for x in (fc.get("aliases") or []) if x]
        units = _units_of(fc)
        for lab in labels:
            same = str(lab).lower() == str(fname).lower()
            base_c = [fname, f"{fname}__clean", f"{fname}__num", f"{fname}__winsorized"] if same else \
                     [f"{fname}__clean", f"{fname}__num", f"{fname}__winsorized", fname]
            _add(fname, lab, base_c)
            for u in units:
                uc = [f"{fname}__{u}", f"{fname}__{u.replace(' ', '')}", f"{fname}__clean", f"{fname}__num"]
                _add(fname, f"{lab}_{u}", uc)
                _add(fname, f"{lab}{u}", uc)
                _add(fname, f"{lab}({u})", uc)
    return {k: v for k, v in aliases.items() if owners.get(k)}


def _norm_col(c):
    s = unicodedata.normalize("NFKC", str(c)).strip().lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)


def _parse_cols(rest):
    """从"列：a, b, c"右侧解析列名列表；过滤说明性文字。"""
    s = (rest or "").strip()
    s = re.sub(r"^[`'\"“”‘’\s]+", "", s)
    # 去掉中文括注（如 sample_id（样品编号）→ sample_id）；保留单位括注如 浓度(mg/L)
    s = re.sub(r"[（(][^）)]*[\u4e00-\u9fff][^）)]*[）)]", "", s)
    s = s.strip().strip("。；;")
    if not s:
        return []
    tokens = re.split(r"[,，、;；|]\s*|\t+", s)
    if len(tokens) == 1:
        tokens = re.split(r"\s+", tokens[0])
    out = []
    for tok in tokens:
        t = tok.strip().strip("`'\"“”‘’[]{}*-• ")
        t = t.strip("。；;，,.")
        if not t or len(t) > 64:
            continue
        if re.search(r"\.(?:csv|tsv|json|md|txt|xlsx)$", t, re.I):
            continue  # 文件名误被"列："语境捕获，不是请求列
        if t.lower() in _COL_STOP or t in _COL_STOP:
            continue
        if not re.match(r"^[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff./%°+()\[\]-]*$", t):
            continue
        # 纯中文长词多为说明句，不是列名
        if len(t) > 24 and all("\u4e00" <= ch <= "\u9fff" for ch in t):
            continue
        if t not in out:
            out.append(t)
        if len(out) >= 40:
            break
    return out


def _merge_cols(a, b):
    out = list(a or [])
    for x in b or []:
        if x not in out:
            out.append(x)
    return out


def parse_workorder_outputs(sources):
    """解析工单文本中的交付文件与列要求。

    sources: [(label, lines), ...]；返回 {"files": [{"file","columns","basis"}], "sources": [...], "unmatched_columns": [...]}
    """
    files, order, unmatched = {}, [], []
    source_labels = []
    for label, lines in sources or []:
        if label not in source_labels:
            source_labels.append(label)
        out_section = False
        col_section = False
        current = None
        last_target = None
        line_list = list(lines or [])
        for idx, raw in enumerate(line_list, 1):
            s = str(raw).rstrip("\r\n").strip()
            if not s:
                continue
            if ANY_HEAD_RE.match(s):
                out_section = bool(OUT_HEAD_RE.search(s)) or bool(re.search(r"输出|交付|output|deliverable", s, re.I))
                if COL_SECTION_HEAD_RE.match(s):
                    col_section = True
                    if current is None:
                        current = last_target
                else:
                    col_section = False
                    current = None
                    last_target = None
            elif COL_SECTION_LINE_RE.match(s):
                col_section = True
                if current is None:
                    current = last_target
            elif OUT_HEAD_RE.search(s):
                out_section = True

            cands = []
            for m in BACKTICK_FILE_RE.finditer(s):
                n = _norm_file(m.group(1))
                if n:
                    cands.append((m.start(), n))
            for m in BARE_FILE_RE.finditer(s):
                n = _norm_file(m.group(1))
                if n:
                    cands.append((m.start(), n))
            cands.sort(key=lambda x: x[0])
            names = []
            for pos, n in cands:
                if n in names:
                    continue
                prefix = s[:pos]
                plow = prefix.lower()
                in_pos = max([plow.rfind(w) for w in
                              ("输入", "读取", "源文件", "input", "read", "source")] + [-1])
                out_pos = max([plow.rfind(w) for w in
                               ("输出", "交付", "生成", "保存", "写入", "导出", "output", "deliver",
                                "save", "write", "export", "produce", "create")] + [-1])
                if in_pos > out_pos:
                    continue
                names.append(n)

            col_match = COL_RE.search(s)
            accept = (out_section or bool(OUT_VERB_RE.search(s)) or
                      ("文件" in s and "名" in s) or bool(col_match and names))
            if re.search(r"(不要求输出|无需输出|不需要输出|不输出|not\s+required|do\s+not\s+output)", s, re.I):
                accept = False
            last_added = None
            if names and accept:
                for n in names:
                    key = n.lower()
                    if key not in files:
                        files[key] = {"file": n, "columns": [], "basis": f"{label}:{idx}"}
                        order.append(key)
                    item = files[key]
                    if not item.get("basis"):
                        item["basis"] = f"{label}:{idx}"
                    current = item
                    last_added = item
                    last_target = item

            # 多行/项目符号列清单（位于"## 输出列 / columns"等小节内）
            bullet_cols = []
            if col_section and not names and not col_match and not ANY_HEAD_RE.match(s):
                bm = BULLET_LINE_RE.match(s)
                if bm:
                    bullet_cols = _parse_cols(bm.group(1))
                elif (len(s) <= 200 and not re.search(r"[：:]", s)
                      and not re.search(r"[。；;！？]", s)):
                    bullet_cols = _parse_cols(s)
                if bullet_cols:
                    target = last_added or current or last_target
                    if target is None and len(order) == 1:
                        target = files[order[0]]
                    if target is not None:
                        target["columns"] = _merge_cols(target["columns"], bullet_cols)
                    else:
                        unmatched.append({"basis": f"{label}:{idx}", "columns": bullet_cols})

            if col_match:
                cols = _parse_cols(col_match.group(1))
                if cols:
                    target = last_added or current
                    if target is None and len(order) == 1:
                        target = files[order[0]]
                    if target is not None:
                        target["columns"] = _merge_cols(target["columns"], cols)
                    else:
                        unmatched.append({"basis": f"{label}:{idx}", "columns": cols})
    result = {"files": [files[k] for k in order], "sources": source_labels}
    if unmatched:
        result["unmatched_columns"] = unmatched
    return result


def _alnum(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", unicodedata.normalize("NFKC", str(s)).lower())


def _csv_header(path: Path):
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return next(csv.reader(f), [])
    except Exception:
        return []


def _copy(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _write_table_full(source: Path, target: Path):
    """整表别名：.tsv 目标真正写制表符；其余表格格式原样复制；返回写入表头。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix.lower() != ".tsv":
        shutil.copyfile(source, target)
        return _csv_header(target) if target.suffix.lower() == ".csv" else []
    with open(source, newline="", encoding="utf-8") as fin:
        reader = csv.reader(fin)
        header = next(reader, [])
        with open(target, "w", newline="", encoding="utf-8") as fout:
            w = csv.writer(fout, delimiter="\t", lineterminator="\n")
            w.writerow(header)
            for row in reader:
                w.writerow(row)
    return header


def _write_xlsx(source: Path, target: Path, mapping=None):
    """由 CSV 源表写 .xlsx（延迟导入 pandas/openpyxl；不可用时返回 (False, [])）。"""
    try:
        import pandas as pd
    except Exception:
        return False, []
    try:
        df = pd.read_csv(source, dtype=str, keep_default_na=False)
        header = list(df.columns)
        if mapping:
            out_df = pd.DataFrame({req: df[src] for req, src in mapping})
        else:
            out_df = df
        target.parent.mkdir(parents=True, exist_ok=True)
        sheet = re.sub(r"[\[\]:*?/\\]", "_", target.stem)[:31] or "cleaned"
        with pd.ExcelWriter(target, engine="openpyxl") as xw:
            out_df.to_excel(xw, index=False, sheet_name=sheet)
        return True, list(out_df.columns)
    except Exception:
        if target.exists():
            try:
                target.unlink()
            except Exception:
                pass
        return False, []


def _write_projected(source: Path, target: Path, mapping):
    """mapping: [(requested_name, source_col), ...]；按请求列顺序写 CSV/TSV 视图。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    delim = "\t" if target.suffix.lower() == ".tsv" else ","
    with open(source, newline="", encoding="utf-8") as fin:
        reader = csv.reader(fin)
        header = next(reader, [])
        idx = {h: i for i, h in enumerate(header)}
        with open(target, "w", newline="", encoding="utf-8") as fout:
            w = csv.writer(fout, delimiter=delim, lineterminator="\n")
            w.writerow([req for req, _ in mapping])
            src_idx = [idx.get(col) for _, col in mapping]
            for row in reader:
                w.writerow([(row[i] if i is not None and i < len(row) else "") for i in src_idx])


def _resolve_source(out: Path, fname: str, item: dict, tables):
    src = item.get("source")
    if isinstance(src, str) and src.strip():
        cand = _norm_file(src) or Path(src).name
        if cand and (out / cand).exists():
            return cand, "explicit"
    base = Path(fname).name
    low = base.lower()
    cleaned = [f"cleaned_{t}.csv" for t in tables if (out / f"cleaned_{t}.csv").exists()]
    if low.endswith((".csv", ".tsv", ".xlsx")):
        if len(cleaned) == 1:
            return cleaned[0], "single_table"
        fkey = _alnum(base)
        best = None
        for t in tables:
            tk = _alnum(t)
            if tk and (tk in fkey or (tk.startswith("table") and len(tk) > 5 and tk[5:] in fkey)):
                if best is None or len(tk) > best[0]:
                    best = (len(tk), f"cleaned_{t}.csv")
        if best and (out / best[1]).exists():
            return best[1], "table_name_match"
        if (out / "merged_master.csv").exists() and any(
                w in fkey for w in ("merge", "master", "combined", "all", "汇总", "合并")):
            return "merged_master.csv", "merged_master_alias"
    if low.endswith(".md") and (out / "quality_report.md").exists():
        if any(w in base for w in ("质量", "报告")) or any(w in low for w in ("report", "quality")):
            return "quality_report.md", "report_alias"
    if low.endswith(".json"):
        if "result" in low and (out / "result.json").exists():
            return "result.json", "result_alias"
        if ("metric" in low or "指标" in base) and (out / "report_metrics.json").exists():
            return "report_metrics.json", "metrics_alias"
        if ("recon" in low or "对账" in base) and (out / "report_reconciliation.json").exists():
            return "report_reconciliation.json", "reconciliation_alias"
        if ("workorder" in low or "工单" in base) and (out / "workorder_spec.json").exists():
            return "workorder_spec.json", "workorder_alias"
    return None, None


def apply_workorder_outputs(out, spec, tables, skill_version="", explicit=None, field_aliases=None):
    """按工单要求生成输出别名文件/列视图，并写 workorder_spec.json。无任何要求时返回 None。"""
    out = Path(out)
    items = []
    for x in list((spec or {}).get("files", []) or []) + list(explicit or []):
        if isinstance(x, str):
            items.append({"file": x})
        elif isinstance(x, dict) and x.get("file"):
            items.append(dict(x))
    if not items:
        return None
    merged = {}
    order = []
    for it in items:
        fn = _norm_file(it.get("file"))
        if not fn:
            continue
        key = fn.lower()
        if key in merged:
            cur = merged[key]
            for k, v in it.items():
                if k == "columns" and v:
                    cur["columns"] = _merge_cols(cur.get("columns") or [], v)
                elif v and k != "file":
                    cur[k] = v
        else:
            it = dict(it)
            it["file"] = fn
            it.setdefault("columns", [])
            merged[key] = it
            order.append(key)
    satisfied, already, unresolved = [], [], []
    tables = list(tables or [])
    alias_map = field_aliases or {}
    for key in order:
        item = merged[key]
        fname = item["file"]
        base = Path(fname).name
        base_low = base.lower()
        target = out / fname
        req_cols = list(item.get("columns") or [])
        basis = item.get("basis", "")
        if target.exists():
            already.append({"file": fname, "reason": "already_present", "basis": basis})
            continue
        if base_low in PLANNED_CORE:
            already.append({"file": fname, "reason": "core_artifact_planned", "basis": basis})
            continue
        if base_low in CORE_FILES:
            src, how = _resolve_source(out, fname, item, tables)
            if src is None:
                unresolved.append({"file": fname, "reason": "core_artifact_not_produced", "basis": basis})
                continue
            _copy(out / src, target)
            satisfied.append({"file": fname, "action": "alias", "source": src, "resolved_by": how,
                              "columns_written": _csv_header(target) if base_low.endswith(".csv") else [],
                              "columns_requested": req_cols, "basis": basis})
            continue
        src, how = _resolve_source(out, fname, item, tables)
        if src is None or not (out / src).exists():
            unresolved.append({
                "file": fname,
                "reason": ("ambiguous_tables" if base_low.endswith((".csv", ".tsv", ".xlsx")) else "no_matching_artifact"),
                "basis": basis,
            })
            continue
        is_xlsx = base_low.endswith(".xlsx")
        if req_cols and src.lower().endswith(".csv") and base_low.endswith((".csv", ".tsv", ".xlsx")):
            header = _csv_header(out / src)
            norm_map = {}
            for h in header:
                norm_map.setdefault(_norm_col(h), []).append(h)
            mapping, missing = [], []
            for req in req_cols:
                if req in header:
                    mapping.append((req, req))
                else:
                    cand = norm_map.get(_norm_col(req), [])
                    if len(cand) == 1:
                        mapping.append((req, cand[0]))
                    else:
                        chosen = None
                        for a in alias_map.get(_norm_col(req), []):
                            if a in header:
                                chosen = a
                                break
                        if chosen:
                            mapping.append((req, chosen))
                        else:
                            missing.append(req)
            if not missing:
                if is_xlsx:
                    ok, written = _write_xlsx(out / src, target, mapping)
                    if not ok:
                        unresolved.append({"file": fname, "reason": "xlsx_export_unavailable", "basis": basis})
                        continue
                else:
                    _write_projected(out / src, target, mapping)
                    written = req_cols
                satisfied.append({"file": fname, "action": "alias_with_columns", "source": src,
                                  "resolved_by": how, "columns_written": written,
                                  "columns_requested": req_cols, "basis": basis})
            else:
                if is_xlsx:
                    ok, written = _write_xlsx(out / src, target, None)
                    if not ok:
                        unresolved.append({"file": fname, "reason": "xlsx_export_unavailable", "basis": basis,
                                           "columns": missing})
                        continue
                else:
                    written = _write_table_full(out / src, target)
                satisfied.append({"file": fname, "action": "alias_full_fallback", "source": src,
                                  "resolved_by": how, "columns_written": written,
                                  "columns_requested": req_cols, "columns_unresolved": missing,
                                  "basis": basis})
                unresolved.append({"file": fname, "reason": "columns_not_found", "columns": missing,
                                   "basis": basis})
        else:
            if is_xlsx:
                ok, written = _write_xlsx(out / src, target, None)
                if not ok:
                    unresolved.append({"file": fname, "reason": "xlsx_export_unavailable", "basis": basis})
                    continue
            else:
                written = _write_table_full(out / src, target)
            satisfied.append({"file": fname, "action": "alias_full", "source": src, "resolved_by": how,
                              "columns_written": written, "columns_requested": req_cols, "basis": basis})
    report = {
        "skill_version": skill_version,
        "tables": tables,
        "requested": [merged[k]["file"] for k in order],
        "requested_details": [merged[k] for k in order],
        "satisfied": satisfied,
        "already_present": already,
        "unresolved": unresolved,
        "sources": list((spec or {}).get("sources", []) or []),
    }
    if (spec or {}).get("unmatched_columns"):
        report["unmatched_columns"] = (spec or {}).get("unmatched_columns")
    (out / "workorder_spec.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return report
