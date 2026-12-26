#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""minimal_run.py — 纯标准库回退流水线（无 pandas 环境使用）。

支持 CSV/TSV/SQLite（只读）；XLSX 需 pandas，在回退模式下记为 failure。
功能范围：单元格乱码/空白修复、缺失分型（不填补）、数值解析、单位换算、日期 ISO 化、
近似主键去重与冲突、边界/IQR/MAD 异常标记与授权后的 drop/winsorize、描述性统计、
质量报告（内嵌指标块）与重算对账、跨表主键对齐、工单指定输出别名、output_contract 自动核对。
不含图表（matplotlib 依赖 pandas）。
"""
import argparse
import csv
import json
import sqlite3
import sys
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_cleaning as rc  # noqa: E402
from units import canonical_unit, unit_conversion_factor  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _read_rows(spec, base_dir: Path):
    path = Path(spec["path"])
    if not path.is_absolute():
        path = base_dir / path
    kind = spec.get("kind", "csv")
    if kind in ("csv", "tsv", "txt"):
        enc, _ = rc.detect_encoding(path)
        if spec.get("encoding") not in (None, "", "auto"):
            enc = spec["encoding"]
        if spec.get("sep") not in (None, "", "auto"):
            sep = spec["sep"]
        elif kind == "tsv":
            sep = "\t"
        else:
            sep, _ = rc.sniff_sep(path, enc)
            sep = sep or ","
        with open(path, newline="", encoding=enc, errors="replace") as f:
            rows = list(csv.reader(f))
        if not rows:
            raise ValueError("空表")
        header = [str(h).strip() for h in rows[0]]
        data = []
        for r in rows[1:]:
            if not any(str(x).strip() for x in r):
                continue
            data.append({header[i]: (str(r[i]) if i < len(r) else "") for i in range(len(header))})
        return path, header, data, f"kind=csv sep={sep!r} encoding={enc}"
    if kind in ("sqlite", "db"):
        query = spec.get("query")
        if not query:
            raise ValueError("sqlite 需要 query")
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            cur = conn.execute(query)
            header = [d[0] for d in cur.description]
            data = [{header[i]: ("" if v is None else str(v)) for i, v in enumerate(r)} for r in cur.fetchall()]
        finally:
            conn.close()
        return path, header, data, f"kind=sqlite query={query!r} (只读)"
    raise ValueError(f"minimal_run 回退模式不支持 kind={kind}（XLSX 需 pandas）")


def _write_rows(path: Path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in header})


def _parse_date(v, formats):
    for fmt in formats:
        try:
            return datetime.strptime(v, fmt).strftime("%Y-%m-%d")
        except Exception:
            continue
    return None


def process_table(tname, spec, cfg, base_dir: Path, out: Path):
    fields_all = cfg.get("fields", {})
    tfields = rc._merged_fields_for_table(fields_all, cfg, tname)
    global_missing = set(cfg.get("missing_codes", ["", "NA", "N/A", "null", "NULL", "None", ""]))
    missing_codes = global_missing
    dedupe_cfg = cfg.get("dedupe")
    path, cols, rows, note = _read_rows(spec, base_dir)
    n_in, n_cols_in = len(rows), len(cols)
    rules, change_log, dropped, outliers, conflicts = [], [], [], [], []
    failures = []
    row_ids = [f"{tname}#{i + 1}" for i in range(len(rows))]

    # ---- 0) 文本/编码修复
    text_rep = {}
    for field, fc in tfields.items():
        if field not in cols:
            continue
        repairs, flags, raws = {}, {}, {}
        for ri, row in enumerate(rows):
            sv = row.get(field, "")
            base_t = rc.sanitize_text(sv)
            repaired, chain = rc.repair_mojibake(base_t)
            cleaned_t = rc.sanitize_text(repaired)
            if cleaned_t != sv:
                raws[ri] = sv
                if chain:
                    flags[ri] = f"encoding_repair:{chain}"
                    action = "encoding_repair"
                else:
                    flags[ri] = "whitespace_normalize"
                    action = "whitespace_normalize"
                repairs[ri] = (sv, cleaned_t, action, chain)
                row[field] = cleaned_t
        if repairs:
            cols += [f"{field}__raw", f"{field}__repair_flag"]
            for ri, row in enumerate(rows):
                row[f"{field}__raw"] = raws.get(ri, "")
                row[f"{field}__repair_flag"] = flags.get(ri, "")
            for ri, (sv, nv, action, chain) in sorted(repairs.items()):
                change_log.append({"row_id": row_ids[ri], "table": tname, "field": field,
                                   "raw_value": sv, "new_value": nv, "action": action,
                                   "rule_id": f"enc-{field}", "basis": f"chain={chain or 'whitespace'}"})
        n_moji = sum(1 for v in repairs.values() if v[2] == "encoding_repair")
        n_ws = sum(1 for v in repairs.values() if v[2] == "whitespace_normalize")
        text_rep[field] = {"encoding_repair": n_moji, "whitespace_normalize": n_ws}
        if repairs:
            rules.append({"table": tname, "rule_id": f"enc-{field}", "field": field, "action": "text_repair",
                          "params": f"encoding_repair={n_moji} whitespace_normalize={n_ws}",
                          "basis": fc.get("basis", ""), "affected_rows": len(repairs)})

    # ---- 1) 缺失分型
    miss_info, miss_by_type = {}, {}
    for field, fc in tfields.items():
        if field not in cols:
            continue
        codes = set(fc.get("missing_codes", [])) | missing_codes
        mtypes = fc.get("missing_types", {}) or {}
        default_type = fc.get("missing_type", "录入缺失")
        mcol = f"{field}__missing_type"
        col = mcol
        if col not in cols:
            cols.append(col)
        by_type, cnt = {}, 0
        is_num = fc.get("kind") == "number"
        explicit_codes = codes | set(mtypes.keys())
        for ri, row in enumerate(rows):
            sv = str(row.get(field, "")).strip()
            mt = ""
            up = sv.upper()
            if sv in explicit_codes or (is_num and (up in rc.LOD_TOKENS or up in rc.NOT_DETECTED_TOKENS
                                                    or (sv.startswith("<") and len(sv) > 1))):
                mt = mtypes.get(sv)
                if not mt:
                    if sv == "":
                        mt = default_type if not mtypes else mtypes.get("", default_type)
                    elif is_num and (up in rc.LOD_TOKENS or (sv.startswith("<") and len(sv) > 1)):
                        mt = "低于检出限"
                    elif is_num and up in rc.NOT_DETECTED_TOKENS:
                        mt = "未检测"
                    else:
                        mt = default_type
            row[mcol] = mt
            if mt:
                cnt += 1
                by_type[mt] = by_type.get(mt, 0) + 1
        miss_info[field] = cnt
        miss_by_type[field] = by_type

    # ---- 2) 数值解析/换算 + 3) 日期解析
    num_vals = {f: {} for f in tfields}
    num_cols = {}
    parse_errors = {}
    conv_info = {}
    date_iso = {f: {} for f in tfields}
    date_err = {}
    for field, fc in tfields.items():
        if field not in cols:
            continue
        kind = fc.get("kind", "text")
        if kind == "number":
            ncol, ccol = f"{field}__num", f"{field}__clean"
            pcol = f"{field}__parse_flag"
            for c in (ncol, ccol, pcol):
                if c not in cols:
                    cols.append(c)
            conv = fc.get("convert_to")
            conv_col = None
            factor = None
            if isinstance(conv, dict) and str(fc.get("unit", "")).strip().lower() not in ("", "unknown", "未知"):
                cu = canonical_unit(conv.get("unit"))
                factor = Decimal(str(conv.get("factor")))
                conv_col = f"{field}__{canonical_unit(cu)}"
                if conv_col not in cols:
                    cols.append(conv_col)
            nconv, pe = 0, 0
            for ri, row in enumerate(rows):
                if row.get(f"{field}__missing_type", ""):
                    row[ncol] = row[ccol] = row[pcol] = ""
                    if conv_col:
                        row[conv_col] = ""
                    continue
                sv = str(row.get(field, "")).strip()
                d, err = rc.parse_decimal(sv, fc.get("thousands"), bool(fc.get("decimal_comma", False)))
                if d is None:
                    row[ncol] = row[ccol] = ""
                    row[pcol] = err or "parse_error"
                    if conv_col:
                        row[conv_col] = ""
                    pe += 1
                    continue
                row[pcol] = ""
                row[ncol] = rc.fmt_dec(d)
                row[ccol] = rc.fmt_dec(d)
                num_vals[field][ri] = d
                if conv_col and factor is not None:
                    cv = d * factor
                    row[conv_col] = rc.fmt_dec(cv)
                    if cv / factor == d:
                        nconv += 1
            parse_errors[field] = pe
            if conv_col is not None:
                conv_info[field] = {"from_unit": canonical_unit(fc.get("unit")), "to_unit": canonical_unit(conv.get("unit")),
                                    "factor": str(conv.get("factor")), "n": len(num_vals[field]),
                                    "roundtrip_ok": nconv == len(num_vals[field])}
        elif kind == "date":
            icol = f"{field}__iso"
            if icol not in cols:
                cols.append(icol)
            formats = fc.get("date_formats") or ["%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日"]
            pe = 0
            for ri, row in enumerate(rows):
                if row.get(f"{field}__missing_type", ""):
                    row[icol] = ""
                    continue
                sv = str(row.get(field, "")).strip()
                if not sv:
                    row[icol] = ""
                    continue
                parsed = {p for p in (_parse_date(sv, [fmt]) for fmt in formats) if p}
                if len(parsed) == 1:
                    row[icol] = next(iter(parsed))
                    date_iso[field][ri] = row[icol]
                elif len(parsed) > 1:
                    row[icol] = ""
                    row[f"{field}__date_flag"] = "date_ambiguous:" + "|".join(sorted(parsed))
                    if f"{field}__date_flag" not in cols:
                        cols.append(f"{field}__date_flag")
                else:
                    row[icol] = ""
                    pe += 1
            date_err[field] = pe

    # ---- 4) 去重
    dup_metrics = {"groups": 0, "dropped_rows": 0, "conflicts": 0}
    keep_idx = list(range(len(rows)))
    if isinstance(dedupe_cfg, dict) and dedupe_cfg.get("keys"):
        keys = dedupe_cfg.get("keys") or []
        if all(k in cols for k in keys):
            flags = dedupe_cfg.get("key_norm", ["strip", "casefold", "fullwidth"])
            rchars = dedupe_cfg.get("remove_chars", [" ", "-", "_"])
            keep_rule = dedupe_cfg.get("keep", "most_complete")
            compare = dedupe_cfg.get("compare_fields") or [f for f in tfields if f in cols and f not in keys]
            groups = {}
            for ri, row in enumerate(rows):
                gk = "|".join(rc.normalize_key(row.get(k, ""), flags, rchars) for k in keys)
                groups.setdefault(gk, []).append(ri)
            drop_set = set()
            for gk, idxs in groups.items():
                if len(idxs) < 2:
                    continue
                dup_metrics["groups"] += 1
                if keep_rule == "last":
                    keeper = idxs[-1]
                elif keep_rule == "first":
                    keeper = idxs[0]
                else:
                    keeper = max(idxs, key=lambda i: sum(1 for c in cols
                                if not c.startswith("__") and rows[i].get(c, "") not in ("", None)))
                for i in idxs:
                    if i == keeper:
                        continue
                    drop_set.add(i)
                    dropped.append({"row_id": row_ids[i], "table": tname, "group_key": gk,
                                    "duplicate_of": row_ids[keeper], "reason": "duplicate",
                                    "keep_rule": keep_rule, "basis": dedupe_cfg.get("basis", "")})
                for cf in compare:
                    if cf not in cols:
                        continue
                    vals = {}
                    for i in idxs:
                        v = str(rows[i].get(cf, "")).strip()
                        if tfields.get(cf, {}).get("kind") == "number" and v != "":
                            d, _ = rc.parse_decimal(v)
                            if d is not None:
                                v = rc.fmt_dec(d)
                        vals[row_ids[i]] = v
                    if len(set(vals.values())) > 1:
                        dup_metrics["conflicts"] += 1
                        conflicts.append({
                            "table": tname, "group_key": gk, "field": cf,
                            "values_json": json.dumps(vals, ensure_ascii=False, sort_keys=True),
                            "distinct_values_json": json.dumps(sorted(set(vals.values())), ensure_ascii=False),
                            "kept_row": row_ids[keeper], "kept_value": rows[keeper].get(cf, ""),
                            "decision": "keep_" + keep_rule, "needs_review": "yes",
                            "basis": dedupe_cfg.get("basis", ""),
                        })
            dup_metrics["dropped_rows"] = len(drop_set)
            keep_idx = [i for i in keep_idx if i not in drop_set]

    # ---- 5) 异常值（bounds + IQR + MAD）
    outliers = []
    outlier_drop = set()
    outlier_info = {}
    for field, fc in tfields.items():
        if fc.get("kind") != "number" or field not in cols:
            continue
        vals_map = {i: num_vals[field][i] for i in keep_idx if i in num_vals[field]}
        if not vals_map:
            outlier_info[field] = {"flagged": 0, "dropped": 0, "winsorized": 0}
            continue
        ocfg = rc.normalize_outlier_cfg(fc, [], field)
        vals = list(vals_map.values())
        med = rc.median_dec(vals)
        mad = rc.median_dec([abs(x - med) for x in vals])
        q1, q3 = rc.quantile_dec(vals, Decimal("0.25")), rc.quantile_dec(vals, Decimal("0.75"))
        iqr = q3 - q1
        k = Decimal(str((fc.get("outliers") or {}).get("iqr_k", ocfg.get("iqr_k", "1.5"))))
        lo_f, hi_f = q1 - k * iqr, q3 + k * iqr
        qmin = Decimal(str(fc["qc_min"])) if fc.get("qc_min") is not None else None
        qmax = Decimal(str(fc["qc_max"])) if fc.get("qc_max") is not None else None
        decision = ocfg.get("decision", "flag")
        auth = ocfg.get("basis_authorization", "")
        methods = ocfg.get("methods", ["bounds", "iqr", "mad"])
        flagged = dropped_n = wins_n = 0
        for i, x in vals_map.items():
            trig, crit = [], []
            if "bounds" in methods and ((qmin is not None and x < qmin) or (qmax is not None and x > qmax)):
                trig.append("bounds")
            if "iqr" in methods and iqr > 0 and (x < lo_f or x > hi_f):
                trig.append("iqr")
            if "mad" in methods and mad > 0 and abs(Decimal("0.6745") * (x - med) / mad) > ocfg.get("mad_threshold", Decimal("3.5")):
                trig.append("mad")
            if not trig:
                continue
            flagged += 1
            rows[i][f"flag_{field}"] = "outlier(" + ";".join(trig) + ")"
            if f"flag_{field}" not in cols:
                cols.append(f"flag_{field}")
            outliers.append({"table": tname, "row_id": row_ids[i], "field": field,
                                 "raw_value": rows[i].get(field, ""), "numeric_value": rc.fmt_dec(x),
                                 "methods": ";".join(trig), "criterion": ";".join(trig),
                                 "decision": decision, "rationale": "minimal_run 异常决策", "basis": auth})
            if decision == "drop":
                outlier_drop.add(i)
                dropped.append({"row_id": row_ids[i], "table": tname, "group_key": "",
                                "duplicate_of": "", "reason": f"outlier:{field}", "keep_rule": "", "basis": auth})
                dropped_n += 1
            elif decision == "winsorize":
                clipped = x
                if "bounds" in trig:
                    if qmin is not None:
                        clipped = max(clipped, qmin)
                    if qmax is not None:
                        clipped = min(clipped, qmax)
                if "iqr" in trig:
                    if x < lo_f:
                        clipped = max(clipped, lo_f)
                    if x > hi_f:
                        clipped = min(clipped, hi_f)
                rows[i][f"{field}__clean"] = rc.fmt_dec(clipped)
                wins_n += 1
        outlier_info[field] = {"flagged": flagged, "dropped": dropped_n, "winsorized": wins_n}
    keep_idx = [i for i in keep_idx if i not in outlier_drop]

    # ---- 写清洗表 + 统计
    rows_out = [rows[i] for i in keep_idx]
    for ri, row in enumerate(rows_out):
        row["__out_row__"] = f"{tname}#{ri + 1}"
    cleaned_path = out / f"cleaned_{tname}.csv"
    _write_rows(cleaned_path, cols, rows_out)
    table_metrics = {"rows_in": n_in, "rows_out": len(rows_out),
                     "cols_in": n_cols_in, "cols_out": len([c for c in cols if not c.startswith("__")]),
                     "fields": {}, "duplicates": dup_metrics,
                     "dropped_rows": len([d for d in dropped if d["table"] == tname]),
                     "outliers_total": len(outliers), "charts": []}
    for field, fc in tfields.items():
        if field not in cols:
            continue
        fm = {"text_repairs": text_rep.get(field, {"encoding_repair": 0, "whitespace_normalize": 0})}
        cnt = miss_info.get(field, 0)
        fm["missing"] = {"count": cnt, "rate_pct": f"{(cnt / len(rows_out) * 100):.2f}" if rows_out else "0.00",
                         "by_type": miss_by_type.get(field, {})}
        if fc.get("kind") == "number":
            fm["parse_errors"] = parse_errors.get(field, 0)
            if field in conv_info:
                fm["conversions"] = conv_info[field]
            clean_col = f"{field}__clean"
            vals = []
            for row in rows_out:
                if row.get(clean_col, "") != "":
                    try:
                        vals.append(Decimal(row[clean_col]))
                    except InvalidOperation:
                        pass
            if vals:
                total = sum(vals, Decimal(0))
                n = len(vals)
                mean = total / Decimal(n)
                std_s = (sum(((x - mean) ** 2 for x in vals), Decimal(0)) / Decimal(n - 1)).sqrt() if n >= 2 else None
                fm["stats"] = {"n_valid": n, "n_missing": cnt, "mean": rc.fmt_dec(rc.round_stat(mean)),
                               "median": rc.fmt_dec(rc.round_stat(rc.median_dec(vals))),
                               "min": rc.fmt_dec(min(vals)), "max": rc.fmt_dec(max(vals)),
                               "sum": rc.fmt_dec(total),
                               "std_sample": rc.fmt_dec(rc.round_stat(std_s)) if std_s is not None else None,
                               "unit": fc.get("unit", ""),
                               "assumption": "基于清洗后非缺失有效记录；未填补；未对聚合表推断总体参数"}
            else:
                fm["stats"] = {"n_valid": 0, "n_missing": cnt, "mean": None, "median": None,
                               "min": None, "max": None, "sum": None, "std_sample": None,
                               "unit": fc.get("unit", ""), "assumption": "无有效数值记录"}
        elif fc.get("kind") == "date":
            fm["parse_errors"] = date_err.get(field, 0)
        if field in outlier_info:
            fm["outliers"] = outlier_info[field]
        table_metrics["fields"][field] = fm
    return table_metrics, rules, change_log, dropped, outliers, conflicts, failures, (path, note)


def minimal_cross_table(out: Path, cfg: dict, fields: dict, table_names: list):
    ccfg = cfg.get("cross_table")
    if not isinstance(ccfg, dict) or not ccfg or ccfg.get("enabled") is False:
        return None
    keys = ccfg.get("keys") or []
    if not keys or len(table_names) < 2:
        return None
    remove_chars = ccfg.get("remove_chars", [" ", "-", "_"])
    key_flags = ccfg.get("key_norm", ["strip", "casefold", "fullwidth", "units"])
    canon_units = dict(ccfg.get("canonical_units") or {})
    fields_map = ccfg.get("field_map") or {}
    priority_tables = [str(x) for x in (ccfg.get("priority_tables") or [])]
    priority_resolutions = 0
    tables = {}
    for t in table_names:
        p = out / f"cleaned_{t}.csv"
        if not p.exists():
            continue
        with open(p, newline="", encoding="utf-8") as f:
            rdr = csv.DictReader(f)
            tables[t] = list(rdr)
    headers = {t: set(rows[0].keys()) if rows else set() for t, rows in tables.items()}
    all_cfg_fields = set(fields)
    for t in table_names:
        all_cfg_fields |= set(rc._merged_fields_for_table(fields, cfg, t))
    compare_fields = ccfg.get("compare_fields")
    if compare_fields is None:
        compare_fields = [fn for fn in sorted(all_cfg_fields)
                          if fn not in keys and sum(1 for t in tables if fn in headers[t]) >= 2]
    kmaps = {}
    for t, rows in tables.items():
        kmap = {}
        tmap = fields_map.get(t) or {}
        kcols = [tmap.get(k, k) for k in keys]
        for row in rows:
            if any(c not in row for c in kcols):
                continue
            nk = "|".join(rc.normalize_key(row[c], key_flags, remove_chars) for c in kcols)
            if nk.replace("|", "").strip() and nk not in kmap:
                kmap[nk] = row
        kmaps[t] = kmap
    all_keys = sorted(set().union(*[set(m) for m in kmaps.values()])) if kmaps else []
    presence = {k: [t for t in table_names if k in kmaps.get(t, {})] for k in all_keys}
    comparisons = {f: {"match": 0, "mismatch": 0, "partial_missing": 0} for f in compare_fields}
    conflicts, merged_rows = [], []

    def val_for(t, row, fname):
        tfields = rc._merged_fields_for_table(fields, cfg, t)
        fc = tfields.get(fname, {})
        if fc.get("kind") == "number":
            target = canonical_unit(canon_units.get(fname)) if canon_units.get(fname) else None
            u = canonical_unit(fc.get("unit", ""))
            conv_col = f"{fname}__{target}" if target else None
            if target and conv_col in row and row.get(conv_col, "") != "":
                return row.get(conv_col, "")
            raw = row.get(f"{fname}__clean", "") or row.get(f"{fname}__num", "")
            if raw and target and u and u != target:
                fac = unit_conversion_factor(u, target)
                if fac is not None:
                    return rc.fmt_dec(Decimal(raw) * fac)
            return raw
        if fc.get("kind") == "date":
            return row.get(f"{fname}__iso", "") or row.get(fname, "")
        return row.get(fname, "")

    for k in all_keys:
        present = presence[k]
        ro = {"key": k, "present_in": ";".join(present), "n_tables": len(present)}
        for fname in compare_fields:
            vals = {}
            for t in present:
                if fname in headers.get(t, set()):
                    v = val_for(t, kmaps[t][k], fname)
                    if str(v) != "":
                        vals[t] = str(v)
            distinct = sorted(set(vals.values()))
            chosen_table = None
            canonical_val = "|".join(distinct)
            resolved = "yes"
            if len(present) < 2:
                status = "single_table"
            elif not distinct:
                status = "no_value"
            elif len(distinct) == 1:
                status = "partial_missing" if len(vals) < len(present) else "match"
                comparisons[fname]["partial_missing" if status == "partial_missing" else "match"] += 1
            else:
                status = "mismatch"
                comparisons[fname]["mismatch"] += 1
                if priority_tables:
                    for pt in priority_tables:
                        if pt in vals:
                            chosen_table = pt
                            canonical_val = vals[pt]
                            priority_resolutions += 1
                            resolved = "no"
                            break
                conflicts.append({"key": k, "field": fname,
                                  "values_json": json.dumps({t: kmaps[t][k].get(fname, "") for t in present},
                                                             ensure_ascii=False, sort_keys=True),
                                  "distinct_values_json": json.dumps(distinct, ensure_ascii=False),
                                  "table_rows_json": "{}", "status": "mismatch", "needs_review": resolved,
                                  "priority_table": chosen_table or "",
                                  "priority_value": canonical_val if chosen_table else "",
                                  "basis": ccfg.get("basis", "minimal cross_table")})
            ro[f"{fname}__canonical"] = canonical_val
            ro[f"{fname}__status"] = status
            if priority_tables:
                ro[f"{fname}__resolved_by"] = chosen_table or ""
            for t in table_names:
                if fname in headers.get(t, set()):
                    ro[f"{t}.{fname}"] = vals.get(t, "")
        merged_rows.append(ro)
    mcols = ["key", "present_in", "n_tables"]
    for f in compare_fields:
        mcols += [f"{f}__canonical", f"{f}__status"]
        if priority_tables:
            mcols.append(f"{f}__resolved_by")
    mcols += [f"{t}.{f}" for t in table_names for f in compare_fields if f in headers.get(t, set())]
    report = {"skill_version": rc.SKILL_VERSION, "enabled": True, "keys": keys, "key_norm": key_flags,
              "remove_chars": remove_chars, "tables": {t: {"rows": len(tables[t]), "keys_unique": len(kmaps.get(t, {})),
                                                            "keys_found": True} for t in tables},
              "keys_total_unique": len(all_keys),
              "keys_in_multiple_tables": sum(1 for k in all_keys if len(presence[k]) >= 2),
              "keys_single_table": sum(1 for k in all_keys if len(presence[k]) == 1),
              "fields_compared": compare_fields,
              "canonical_units": {f: canonical_unit(u) for f, u in canon_units.items()},
              "comparisons": comparisons, "conflicts_total": len(conflicts),
              "priority_tables": priority_tables, "priority_resolutions": priority_resolutions,
              "merged_rows": len(merged_rows), "unit_harmonization": [], "basis": ccfg.get("basis", "")}
    (out / "cross_table_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
                                                 encoding="utf-8")
    conf_cols = ["key", "field", "values_json", "distinct_values_json", "table_rows_json", "status",
                 "needs_review", "basis"]
    if priority_tables:
        conf_cols += ["priority_table", "priority_value"]
    _write_rows(out / "cross_table_conflicts.csv", conf_cols, conflicts)
    _write_rows(out / "merged_master.csv", mcols, merged_rows)
    return report


def _reconcile_minimal(out: Path, metrics: dict) -> dict:
    """纯标准库重算对账：重读清洗表/明细 CSV 与报告内嵌指标逐项比对。"""
    checks, mismatches = [], []

    def add(metric, reported, recomputed):
        ok = rc._norm_val(reported) == rc._norm_val(recomputed)
        checks.append({"metric": metric, "reported": reported, "recomputed": recomputed, "match": ok})
        if not ok:
            mismatches.append({"metric": metric, "reported": reported, "recomputed": recomputed})

    def read_rows(path: Path):
        if not path.exists():
            return []
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    report_text = (out / "quality_report.md").read_text(encoding="utf-8")
    embedded = rc._extract_embedded_metrics(report_text)
    disk = json.loads((out / "report_metrics.json").read_text(encoding="utf-8"))
    add("embedded_equals_metrics_file", embedded == disk, True)
    dropped = read_rows(out / "dropped.csv")
    outliers = read_rows(out / "outliers.csv")
    conflicts = read_rows(out / "conflicts.csv")
    for tname, tm in disk["tables"].items():
        rows = read_rows(out / f"cleaned_{tname}.csv")
        if not rows and tm["rows_out"] != 0:
            add(f"tables.{tname}.exists", True, False)
            continue
        add(f"tables.{tname}.rows_out", tm["rows_out"], len(rows))
        d_dup = sum(1 for d in dropped if d["table"] == tname and d["reason"] == "duplicate")
        d_out = sum(1 for d in dropped if d["table"] == tname and d["reason"].startswith("outlier"))
        add(f"tables.{tname}.dropped_duplicates", tm["duplicates"]["dropped_rows"], d_dup)
        add(f"tables.{tname}.dropped_rows_total", tm["dropped_rows"], d_dup + d_out)
        add(f"tables.{tname}.conflicts", tm["duplicates"]["conflicts"],
            sum(1 for c in conflicts if c["table"] == tname))
        add(f"tables.{tname}.outliers_total", tm["outliers_total"],
            sum(1 for o in outliers if o["table"] == tname))
        cols = set(rows[0].keys()) if rows else set()
        for field, fm in tm["fields"].items():
            mcol = f"{field}__missing_type"
            if mcol in cols:
                add(f"tables.{tname}.{field}.missing_count", fm.get("missing", {}).get("count", 0),
                    sum(1 for r in rows if r[mcol] != ""))
            pcol = f"{field}__parse_flag"
            if pcol in cols:
                add(f"tables.{tname}.{field}.parse_errors", fm.get("parse_errors", 0),
                    sum(1 for r in rows if r[pcol] != ""))
            st = fm.get("stats")
            ccol = f"{field}__clean"
            if st and ccol in cols:
                vals = []
                for r in rows:
                    if r[ccol] == "":
                        continue
                    try:
                        vals.append(Decimal(r[ccol]))
                    except InvalidOperation:
                        continue
                add(f"tables.{tname}.{field}.stats.n_valid", st["n_valid"], len(vals))
                if vals:
                    total = sum(vals, Decimal(0))
                    add(f"tables.{tname}.{field}.stats.sum", st["sum"], rc.fmt_dec(total))
                    add(f"tables.{tname}.{field}.stats.min", st["min"], rc.fmt_dec(min(vals)))
                    add(f"tables.{tname}.{field}.stats.max", st["max"], rc.fmt_dec(max(vals)))
                    add(f"tables.{tname}.{field}.stats.mean", st["mean"],
                        rc.fmt_dec(rc.round_stat(total / Decimal(len(vals)))))
                    add(f"tables.{tname}.{field}.stats.median", st["median"],
                        rc.fmt_dec(rc.round_stat(rc.median_dec(vals))))
    return {"skill_version": rc.SKILL_VERSION, "all_match": len(mismatches) == 0,
            "n_checks": len(checks), "n_mismatch": len(mismatches),
            "mismatches": mismatches, "checks": checks}


def run_minimal(cfg: dict, workdir: Path, strict: bool = False, out_dir=None) -> int:
    errors, warnings = rc.validate_config(cfg)
    if errors:
        print("CONFIG 校验失败:", *errors, sep="\n  - ")
        return 3
    out = Path(out_dir).resolve() if out_dir else workdir / "out"
    if out.exists() and any(out.iterdir()):
        import shutil
        backup = out.parent / f"{out.name}.backup.{datetime.now().strftime('%Y%m%d%H%M%S')}"
        try:
            shutil.move(str(out), str(backup))
        except Exception:
            pass
    out.mkdir(parents=True, exist_ok=True)
    (out / "charts").mkdir(exist_ok=True)
    (out / "scripts").mkdir(exist_ok=True)
    try:
        import shutil as _sh
        _sh.copy2(__file__, out / "scripts" / "minimal_run.py")
    except Exception:
        pass
    base_dir = Path(cfg.get("_base_dir", "."))
    case_id = cfg.get("case_id", "unknown")
    fields = cfg.get("fields", {})
    rules, change_log, dropped, outliers, conflicts, failures, input_info = [], [], [], [], [], [], []
    uncertainties, warnings_out = [], []
    all_metrics = {"skill_version": rc.SKILL_VERSION, "case_id": case_id, "tables": {},
                   "engine": "minimal_run (stdlib)"}
    for spec in cfg.get("inputs", []):
        tname = spec.get("name", "table")
        try:
            tm, r_, cl_, dr_, ol_, cf_, fa_, (path, note) = process_table(tname, spec, cfg, base_dir, out)
        except Exception as exc:
            failures.append({"step": "read", "input": tname, "error": str(exc)})
            continue
        input_info.append({"name": tname, "path": spec.get("path", ""),
                           "sha256": rc.sha256(path), "bytes": path.stat().st_size})
        rules += r_
        change_log += cl_
        dropped += dr_
        outliers += ol_
        conflicts += cf_
        failures += fa_
        all_metrics["tables"][tname] = tm
    if not all_metrics["tables"]:
        rc._write_empty_outputs(out, case_id, failures, warnings)
        return 2
    cross = minimal_cross_table(out, cfg, fields, list(all_metrics["tables"].keys()))
    if cross:
        all_metrics["cross_table"] = cross
    summary = {
        "rows_in": sum(t["rows_in"] for t in all_metrics["tables"].values()),
        "rows_out": sum(t["rows_out"] for t in all_metrics["tables"].values()),
        "missing_cells": sum(f.get("missing", {}).get("count", 0)
                             for t in all_metrics["tables"].values() for f in t["fields"].values()),
        "parse_errors": sum(f.get("parse_errors", 0)
                            for t in all_metrics["tables"].values() for f in t["fields"].values()),
        "outliers_flagged": sum(t["outliers_total"] for t in all_metrics["tables"].values()),
        "duplicates_dropped": sum(t["duplicates"]["dropped_rows"] for t in all_metrics["tables"].values()),
        "conflicts": sum(t["duplicates"]["conflicts"] for t in all_metrics["tables"].values()),
        "text_repairs": sum(f.get("text_repairs", {}).get("encoding_repair", 0)
                            + f.get("text_repairs", {}).get("whitespace_normalize", 0)
                            for t in all_metrics["tables"].values() for f in t["fields"].values()),
        "cross_table_conflicts": (cross or {}).get("conflicts_total", 0),
        "cell_changes": len(change_log),
    }
    all_metrics["summary"] = summary
    rc._write_csv(out / "rules.csv", ["table", "rule_id", "field", "action", "params", "basis", "affected_rows"], rules)
    rc._write_csv(out / "change_log.csv", ["row_id", "table", "field", "raw_value", "new_value", "action",
                                           "rule_id", "basis"], change_log)
    rc._write_csv(out / "dropped.csv", ["row_id", "table", "group_key", "duplicate_of", "reason",
                                        "keep_rule", "basis"], dropped)
    rc._write_csv(out / "outliers.csv", ["table", "row_id", "field", "raw_value", "numeric_value", "methods",
                                         "criterion", "decision", "rationale", "basis"], outliers)
    rc._write_csv(out / "conflicts.csv", ["table", "group_key", "field", "values_json", "distinct_values_json",
                                          "kept_row", "kept_value", "decision", "needs_review", "basis"], conflicts)
    rc._write_csv(out / "quality_issues.csv", ["table", "field", "issue_type", "count", "rate_pct", "action", "basis"],
                  rc._build_quality_issues(all_metrics, fields, dropped, conflicts, outliers, change_log))
    report_text = rc._build_report(all_metrics, fields, failures, warnings, uncertainties)
    (out / "quality_report.md").write_text(report_text, encoding="utf-8")
    (out / "report_metrics.json").write_text(json.dumps(all_metrics, ensure_ascii=False, indent=2, sort_keys=True),
                                             encoding="utf-8")
    recon = _reconcile_minimal(out, all_metrics)
    (out / "report_reconciliation.json").write_text(json.dumps(recon, ensure_ascii=False, indent=2, sort_keys=True),
                                                    encoding="utf-8")
    rc._write_result_json(out, case_id, failures, uncertainties, summary, input_info, change_log, all_metrics)
    if cfg.get("workorder_spec") or cfg.get("workorder_outputs"):
        try:
            import workorder_spec
            alias_map = workorder_spec.build_field_aliases(fields, cfg.get("table_fields"))
            wo_res = workorder_spec.apply_workorder_outputs(
                out, cfg.get("workorder_spec"), list(all_metrics["tables"].keys()),
                rc.SKILL_VERSION, explicit=cfg.get("workorder_outputs"), field_aliases=alias_map)
            if wo_res:
                rc._update_result_json_workorder(out)
                rc.log(f"工单输出: requested={len(wo_res.get('requested', []))} "
                       f"satisfied={len(wo_res.get('satisfied', []))} "
                       f"unresolved={len(wo_res.get('unresolved', []))}")
        except Exception as exc:
            failures.append({"step": "workorder_outputs", "error": str(exc)})
    rc._apply_output_contract(out, cfg.get("case_json"), base_dir)
    rc._write_evidence_manifest(out, case_id, input_info)
    rc._write_run_manifest(out, cfg, cfg.get("workorder", []), failures, cfg.get("seed", 0), time.time(), warnings)
    if strict and not recon["all_match"]:
        return 4
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="纯标准库回退清洗流水线 (CSV/TSV/SQLite)")
    ap.add_argument("config", nargs="?", help="CONFIG .py 路径（基本类型配置）")
    ap.add_argument("--auto", metavar="CASE_DIR", default=None)
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args(argv)
    if args.auto:
        case_dir = Path(args.auto).resolve()
        workdir = Path(args.workdir).resolve() if args.workdir else case_dir / "_auto_work"
        workdir.mkdir(parents=True, exist_ok=True)
        import suggest_config
        try:
            cfg = suggest_config.suggest_from_case_dir(case_dir)
            cfg["_base_dir"] = str(case_dir)
            if not cfg.get("inputs"):
                raise ValueError("未发现可用数据表")
        except Exception as exc:
            print(f"--auto 配置推断失败: {exc}", file=sys.stderr)
            return 3
        return run_minimal(cfg, workdir, strict=args.strict, out_dir=args.out)
    if not args.config:
        ap.error("需要 config 或 --auto CASE_DIR")
    p = Path(args.config).resolve()
    workdir = Path(args.workdir).resolve() if args.workdir else p.parent
    ns = {}
    exec(compile(p.read_text(encoding="utf-8-sig"), str(p), "exec"), ns)
    cfg = ns.get("CONFIG")
    if not isinstance(cfg, dict):
        print("config 中未找到 CONFIG", file=sys.stderr)
        return 3
    cfg["_base_dir"] = str(p.parent)
    return run_minimal(cfg, workdir, strict=args.strict, out_dir=args.out)


if __name__ == "__main__":
    raise SystemExit(main())
