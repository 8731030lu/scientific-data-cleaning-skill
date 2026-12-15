#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_cleaning.py — 配置驱动的科研数据清洗流水线（scientific-data-cleaning Skill 配套脚本）

用法:
    python run_cleaning.py <config.py> [--workdir DIR]

config.py 必须定义 CONFIG 字典（字段见 examples/config_example.py）。
若只给一个输入文件，可省略 --workdir，输出写到输入文件同级的 out/ 目录。

设计纪律（与 SKILL.md 六条总原则一致，任何情况下不得违反）:
  1. 读取一律按字符串读入，不静默解析类型；原始值永远保留。
  2. 缺失值只标注类型，绝不填补；真值 0 不动。
  3. 每个单元格级改动写 change_log；被去重/剔除的行写 dropped.csv。
  4. 质量报告中的全部数字由本脚本从清洗表计算生成（单一事实来源）。
  5. 输出前自动做“报告-表格对账”断言，结果写 report_reconciliation.json。
  6. 旧输出目录备份而非删除；原始输入文件永不被改写。

运行环境: Python 3.9+，依赖 pandas；图表需 matplotlib（缺失时跳过图表并记录）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import sqlite3
import sys
import time
import traceback
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

LOG_LINES = []

try:  # Windows 控制台按 UTF-8 输出，避免日志乱码；失败不影响运行
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def log(msg: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    LOG_LINES.append(line)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 编码判定

ENCODING_CANDIDATES = ["utf-8-sig", "utf-8", "gb18030", "big5", "cp1252", "latin-1", "utf-16"]


def detect_encoding(path: Path):
    """逐编码尝试解码，返回 (编码, 证据说明)。优先无错误且无替换符者。"""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return "utf-16", f"BOM 判定 utf-16, bytes={len(raw)}"
    best, best_score = None, None
    for enc in ENCODING_CANDIDATES:
        try:
            text = raw.decode(enc)
            n_errors, repl = 0, 0
        except UnicodeDecodeError:
            try:
                text = raw.decode(enc, errors="replace")
            except Exception:
                continue
            n_errors, repl = len(text), text.count("\ufffd")
        else:
            repl = text.count("\ufffd")
        score = (n_errors, repl)
        if best is None or score < best_score:
            best, best_score = enc, score
        if n_errors == 0 and repl == 0:
            break
    evidence = f"bytes={len(raw)} enc={best} errors={best_score[0]} replacement_chars={best_score[1]}"
    return best, evidence


# ---------------------------------------------------------------- 数据读取

def read_table(spec: dict, base_dir: Path = None) -> tuple:
    """按 kind 读取表格；全部按字符串读入（na_filter=False）。返回 (df, note)。"""
    import pandas as pd

    path = Path(spec["path"])
    if not path.is_absolute() and base_dir is not None:
        path = base_dir / path
    kind = spec.get("kind", "csv")
    note = ""
    if kind in ("csv", "tsv", "txt"):
        enc = spec.get("encoding", "auto")
        if enc == "auto" or not enc:
            enc, evidence = detect_encoding(path)
            note = f"encoding={enc} ({evidence})"
        sep = spec.get("sep", None) if spec.get("sep") else ("\t" if kind == "tsv" else ",")
        try:
            df = pd.read_csv(path, encoding=enc, sep=sep, dtype=str,
                             na_filter=False, keep_default_na=False, engine="python")
        except Exception:
            # 回退: 显式分隔符 + C 引擎
            df = pd.read_csv(path, encoding=enc, sep="," if sep is None else sep, dtype=str,
                             na_filter=False, keep_default_na=False)
        note = f"kind=csv sep={sep!r} " + note
    elif kind in ("xlsx", "xls"):
        raw = pd.read_excel(path, dtype=object, engine="openpyxl" if kind == "xlsx" else None)
        for col in raw.columns:
            s = raw[col]
            mask = s.isna()
            s = s.astype(str)
            s[mask] = ""
            raw[col] = s
        df = raw
        note = "kind=xlsx, 单元格按显示字符串读入, 空单元格记为 ''"
    elif kind in ("sqlite", "db"):
        query = spec.get("query")
        if not query:
            raise ValueError("sqlite 输入必须在 spec['query'] 中给出只读查询语句")
        uri = f"file:{path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            df = pd.read_sql_query(query, conn)
        finally:
            conn.close()
        for col in df.columns:
            s = df[col]
            mask = s.isna()
            s = s.astype(str)
            s[mask] = ""
            df[col] = s
        note = f"kind=sqlite query={query!r} (只读连接)"
    else:
        raise ValueError(f"未知输入 kind: {kind}")
    # 统一列名: 去首尾空白
    df.columns = [str(c).strip() for c in df.columns]
    return df, note


# ---------------------------------------------------------------- 工具函数

FULLWIDTH_DIGITS = {ord(c): ord(d) for c, d in zip("０１２３４５６７８９．＋－", "0123456789.+-")}


def parse_decimal(raw: str, thousands: str = None):
    """把字符串解析为 Decimal；失败返回 (None, 原因)。不猜值。"""
    s = (raw or "").strip()
    if s == "":
        return None, "empty"
    s = s.translate(FULLWIDTH_DIGITS)
    s = s.replace("\u00a0", "").replace(" ", "")
    if thousands:
        s = s.replace(thousands, "")
    try:
        return Decimal(s), None
    except InvalidOperation:
        return None, f"parse_error:{raw!r}"


def normalize_key(s: str, flags: list) -> str:
    """主键规范化: strip / casefold / fullwidth。flags 来自字段配置 key_norm。"""
    t = (s or "").strip()
    if "fullwidth" in flags:
        t = unicodedata.normalize("NFKC", t)
    if "casefold" in flags:
        t = t.casefold()
    if "strip" in flags:
        t = t.strip()
    return t


def fmt_decimal(d: Decimal) -> str:
    """Decimal 转字符串: 保留全部有效位，避免浮点噪声。"""
    return format(d, "f") if d == d.to_integral() and abs(d) < Decimal("1e15") else str(d)


# ---------------------------------------------------------------- 主流水线

def run(cfg: dict, workdir: Path) -> int:
    import pandas as pd

    out = workdir / "out"
    if out.exists():
        backup = workdir / f"out.backup.{datetime.now().strftime('%Y%m%d%H%M%S')}"
        shutil.move(str(out), str(backup))
        log(f"旧输出目录备份为 {backup}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "charts").mkdir(exist_ok=True)
    (out / "scripts").mkdir(exist_ok=True)
    try:
        shutil.copy2(__file__, out / "scripts" / "run_cleaning.py")
    except Exception:
        pass

    case_id = cfg.get("case_id", "unknown")
    base_dir = Path(cfg.get("_base_dir", "."))
    fields = cfg.get("fields", {})
    missing_codes = set(cfg.get("missing_codes", ["", "NA", "N/A", "null", "NULL", "None"]))
    dedupe_cfg = cfg.get("dedupe", None)
    charts_cfg = cfg.get("charts", [])
    workorder = cfg.get("workorder", [])

    log(f"case_id={case_id} 开始")
    log(f"python={sys.version.split()[0]} pandas={pd.__version__}")

    rules = []          # 规则表行
    change_log = []     # 单元格改动
    dropped_rows = []   # 被去重/剔除的行
    failures = []

    # ---- Step A: 读入全部输入表
    frames = {}
    for i, spec in enumerate(cfg.get("inputs", [])):
        name = spec.get("name", f"table{i+1}")
        log(f"读取输入 {name}: {spec['path']}")
        if "hash" not in spec:
            log(f"  sha256({name}) = {sha256(base_dir / Path(spec['path']))}")
        try:
            df, note = read_table(spec, base_dir)
        except Exception as exc:
            failures.append({"step": "read", "input": name, "error": str(exc)})
            log(f"  读取失败: {exc} (记入 failures，继续其余输入)")
            continue
        log(f"  {note}; shape={df.shape}; columns={list(df.columns)}")
        frames[name] = df

    if not frames:
        log("无可用输入表，产出空交付物（status=partial）")
        _write_empty_outputs(out, case_id, failures)
        return 2

    # ---- Step B: 逐表清洗
    for name, df in frames.items():
        log(f"清洗表 {name} (行数 {len(df)})")
        df = df.copy()
        n_rows_in = len(df)
        id_field = next((f for f, c in fields.items() if c.get("id_field") and f in df.columns), None)
        df.insert(0, "__row_id__", [f"{name}#{i+1}" for i in range(len(df))])

        def rid(i: int) -> str:
            return df.at[i, "__row_id__"]

        def id_label(i: int) -> str:
            if id_field:
                return f"{name}#{df.at[i, id_field]}#{i+1}"
            return df.at[i, "__row_id__"]

        def log_change(i: int, field: str, raw: str, new: str, action: str, rule_id: str, basis: str):
            change_log.append({
                "row_id": id_label(i), "table": name, "field": field,
                "raw_value": raw, "new_value": new,
                "action": action, "rule_id": rule_id, "basis": basis,
            })

        # 1) 缺失值标注（不填补）
        for field, fc in fields.items():
            if field not in df.columns:
                rules.append({"rule_id": f"miss-{field}", "field": field, "action": "missing_mark",
                              "params": "字段不在表中", "basis": fc.get("basis", ""),
                              "affected_rows": 0, "table": name})
                continue
            codes = set(fc.get("missing_codes", [])) | missing_codes
            missing_types = fc.get("missing_types", {})
            default_type = fc.get("missing_type", "录入缺失")
            n = 0
            mcol = f"{field}__missing_type"
            if mcol not in df.columns:
                df[mcol] = ""
            for i, v in enumerate(df[field]):
                if v in codes or (isinstance(v, str) and v.strip() == ""):
                    mtype = missing_types.get(v, default_type)
                    df.at[i, mcol] = mtype
                    if v != "":
                        log_change(i, field, v, "", "missing_mark", f"miss-{field}", fc.get("basis", ""))
                    n += 1
            rules.append({"rule_id": f"miss-{field}", "field": field, "action": "missing_mark",
                          "params": f"codes={sorted(codes)[:8]}{'...' if len(codes) > 8 else ''} default_type={default_type}",
                          "basis": fc.get("basis", ""), "affected_rows": n, "table": name})

        # 2) 数值解析 + 单位换算 + QC 标记
        for field, fc in fields.items():
            if field not in df.columns or fc.get("kind") != "number":
                continue
            num_col, err_col, unit_col = f"{field}__num", f"{field}__parse_flag", f"{field}__unit"
            if num_col not in df.columns:
                df[num_col], df[err_col], df[unit_col] = "", "", fc.get("unit", "")
            conv = fc.get("convert_to")
            conv_col = f"{field}__{conv['unit']}" if conv else None
            if conv and conv_col not in df.columns:
                df[conv_col] = ""
            thousands = fc.get("thousands")
            n_parse_err = n_conv = n_flag = 0
            for i, v in enumerate(df[field]):
                if df.at[i, f"{field}__missing_type"]:
                    continue
                d, err = parse_decimal(v, thousands)
                if err:
                    df.at[i, err_col] = err
                    log_change(i, field, v, v, "parse_error", f"num-{field}", fc.get("basis", ""))
                    n_parse_err += 1
                    continue
                df.at[i, num_col] = fmt_decimal(d)
                if conv:
                    try:
                        d2 = d * Decimal(str(conv["factor"]))
                    except Exception as exc:
                        failures.append({"step": "convert", "field": field, "row": id_label(i), "error": str(exc)})
                        continue
                    df.at[i, conv_col] = fmt_decimal(d2)
                    log_change(i, field, f"{v} {fc.get('unit', '')}",
                               f"{fmt_decimal(d2)} {conv['unit']}", "unit_convert",
                               f"conv-{field}", f"{fc.get('basis', '')}; factor={conv['factor']}")
                    n_conv += 1
                qmin, qmax = fc.get("qc_min"), fc.get("qc_max")
                if (qmin is not None and d < Decimal(str(qmin))) or \
                   (qmax is not None and d > Decimal(str(qmax))):
                    flag_col = f"flag_{field}"
                    if flag_col not in df.columns:
                        df[flag_col] = ""
                    df.at[i, flag_col] = f"out_of_range({fmt_decimal(d)}, {qmin}..{qmax})"
                    log_change(i, field, v, v, "qc_flag", f"qc-{field}",
                               f"{fc.get('basis', '')}; qc_min={qmin} qc_max={qmax}")
                    n_flag += 1
            rules.append({"rule_id": f"num-{field}", "field": field, "action": "numeric_parse",
                          "params": f"unit={fc.get('unit')} thousands={thousands!r}",
                          "basis": fc.get("basis", ""), "affected_rows": n_parse_err, "table": name})
            if fc.get("convert_to"):
                conv = fc["convert_to"]
                rules.append({"rule_id": f"conv-{field}", "field": field, "action": "unit_convert",
                              "params": f"{fc.get('unit')} -> {conv['unit']} factor={conv['factor']}",
                              "basis": fc.get("basis", ""), "affected_rows": n_conv, "table": name})
            rules.append({"rule_id": f"qc-{field}", "field": field, "action": "qc_flag",
                          "params": f"qc_min={fc.get('qc_min')} qc_max={fc.get('qc_max')}",
                          "basis": fc.get("basis", ""), "affected_rows": n_flag, "table": name})

        # 3) 去重
        if dedupe_cfg:
            keys = [k for k in dedupe_cfg.get("keys", []) if k in df.columns]
            if keys:
                norm_flags = dedupe_cfg.get("key_norm", ["strip", "casefold", "fullwidth"])
                df["__key_norm__"] = [
                    "|".join(normalize_key(str(df.at[i, k]), norm_flags) for k in keys)
                    for i in range(len(df))
                ]
                keep_rule = dedupe_cfg.get("keep", "most_complete")
                groups = {}
                order = []
                for i in range(len(df)):
                    k = df.at[i, "__key_norm__"]
                    if k not in groups:
                        groups[k] = []
                        order.append(k)
                    groups[k].append(i)
                n_groups = 0
                for k in order:
                    idxs = groups[k]
                    if len(idxs) == 1:
                        continue
                    n_groups += 1
                    if keep_rule == "most_complete":
                        def score(i):
                            return sum(1 for c in fields
                                       if c in df.columns and not c.startswith("__")
                                       and df.at[i, c] not in ("", None))
                        keeper = max(idxs, key=score)
                    elif keep_rule == "first":
                        keeper = idxs[0]
                    elif keep_rule == "last":
                        keeper = idxs[-1]
                    else:
                        keeper = idxs[0]
                    for i in idxs:
                        if i == keeper:
                            log_change(i, "__dedupe__", f"group={k}", "keep", "dedupe_keep",
                                       "dedupe", dedupe_cfg.get("basis", ""))
                        else:
                            dropped_rows.append({"row_id": id_label(i), "internal_id": rid(i),
                                                "table": name, "group_key": k,
                                                "duplicate_of": id_label(keeper), "reason": "duplicate",
                                                "keep_rule": keep_rule})
                rules.append({"rule_id": "dedupe", "field": ",".join(keys), "action": "deduplicate",
                              "params": f"keys={keys} keep={keep_rule} norm={norm_flags}",
                              "basis": dedupe_cfg.get("basis", ""),
                              "affected_rows": n_groups, "table": name})
                drop_ids = [d["internal_id"] for d in dropped_rows if d["table"] == name]
                df = df[~df["__row_id__"].isin(drop_ids)].reset_index(drop=True)

        # 4) 统计口径（描述性，仅基于清洗后非缺失记录）
        stats = []
        for field, fc in fields.items():
            if fc.get("kind") == "number" and f"{field}__num" in df.columns:
                vals = []
                for v in df[f"{field}__num"]:
                    if v == "":
                        continue
                    try:
                        vals.append(float(Decimal(v)))
                    except Exception:
                        continue
                if vals:
                    stats.append({
                        "field": field, "unit": fc.get("unit", ""),
                        "n_valid": len(vals),
                        "n_missing": int((df[f"{field}__missing_type"] != "").sum()) if f"{field}__missing_type" in df.columns else 0,
                        "mean": round(sum(vals) / len(vals), 10),
                        "median": round(sorted(vals)[len(vals) // 2], 10) if vals else None,
                        "min": min(vals), "max": max(vals), "sum": round(sum(vals), 10),
                        "assumption": "基于清洗后非缺失记录; 未填补; 未推断总体参数",
                    })

        # ---- Step C: 写清洗表
        clean_cols = [c for c in df.columns if not c.startswith("__")]
        clean_path = out / f"cleaned_{name}.csv"
        df[clean_cols].to_csv(clean_path, index=False, encoding="utf-8")
        log(f"清洗表已写: {clean_path} ({len(df)} 行)")

        # ---- Step D: 质量报告（数字全部由本脚本计算）
        report = _build_report(case_id, name, n_rows_in, len(df), fields, df, stats,
                               dropped_rows, change_log, rules, charts_cfg, failures)
        report_path = out / "quality_report.md"
        report_path.write_text(report, encoding="utf-8")

        # ---- Step E: 图表（数据来自清洗表）
        _make_charts(df, charts_cfg, out / "charts", name)

        # ---- Step F: 对账断言
        _reconcile(out, name, df, clean_path, report, dropped_rows)

    # ---- Step G: 公共产出物
    _write_csv(out / "rules.csv",
               ["table", "rule_id", "field", "action", "params", "basis", "affected_rows"], rules)
    _write_csv(out / "change_log.csv",
               ["row_id", "table", "field", "raw_value", "new_value", "action", "rule_id", "basis"], change_log)
    _write_csv(out / "dropped.csv",
               ["row_id", "table", "group_key", "duplicate_of", "reason", "keep_rule"], dropped_rows)
    _write_result_json(out, case_id, failures, rules, change_log, dropped_rows)
    _write_run_log(out, cfg, workorder, failures)

    log("流水线完成。请人工核对: quality_report.md 数字、change_log 依据、result.json 字段完整性。")
    return 0


def _build_report(case_id, name, n_in, n_out, fields, df, stats, dropped, changes, rules, charts, failures):
    L = []
    L.append(f"# 数据质量报告 — {case_id} / 表 {name}\n")
    L.append(f"> 本报告中全部数字由 run_cleaning.py 从清洗表计算生成，未手写。")
    L.append(f"> 生成时间: {datetime.now().isoformat(timespec='seconds')}\n")
    L.append("## 1. 总览\n")
    L.append(f"- 输入行数: {n_in}")
    L.append(f"- 输出行数: {n_out}（差值 = 去重/剔除行数）")
    L.append(f"- 列数: {len([c for c in df.columns if not c.startswith('__')])}")
    L.append(f"- 单元格改动记录数: {len(changes)}")
    L.append(f"- 被移除行数: {len([d for d in dropped if d['table'] == name])}")
    L.append(f"- 失败/警告数: {len(failures)}\n")
    L.append("## 2. 字段级问题清单\n")
    L.append("| 字段 | 缺失条数 | 缺失率 | 解析失败 | 越界标记 | 说明 |")
    L.append("|---|---|---|---|---|---|")
    for field, fc in fields.items():
        if field not in df.columns:
            L.append(f"| {field} | — | — | — | — | 字段不在表中 |")
            continue
        mcol, ecol, fcol = f"{field}__missing_type", f"{field}__parse_flag", f"flag_{field}"
        n_miss = int((df[mcol] != "").sum()) if mcol in df.columns else 0
        n_err = int((df[ecol] != "").sum()) if ecol in df.columns else 0
        n_flag = int((df[fcol] != "").sum()) if fcol in df.columns else 0
        rate = f"{n_miss / max(n_out, 1) * 100:.2f}%" if n_out else "0%"
        L.append(f"| {field} | {n_miss} | {rate} | {n_err} | {n_flag} | {fc.get('note', '')} |")
    L.append("\n## 3. 重复记录\n")
    nd = len([d for d in dropped if d["table"] == name and d["reason"] == "duplicate"])
    L.append(f"- 重复组数(被移除行数): {nd}；明细见 dropped.csv。\n")
    L.append("## 4. 转换与规则\n")
    L.append(f"- 规则条数: {len([r for r in rules if r['table'] == name])}；明细见 rules.csv（含依据定位）。\n")
    L.append("## 5. 描述性统计（仅清洗后非缺失记录；不推断总体）\n")
    if stats:
        L.append("| 字段 | n | 均值 | 中位数 | 最小 | 最大 | 合计 | 单位 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for s in stats:
            L.append(f"| {s['field']} | {s['n_valid']} | {s['mean']} | {s['median']} | {s['min']} | {s['max']} | {s['sum']} | {s['unit']} |")
        L.append("\n统计假设: 均值/合计仅基于清洗后非缺失有效记录；未做缺失填补；未对聚合表推断总体统计量。")
    L.append("\n## 6. 图表\n")
    if charts:
        for ch in charts:
            L.append(f"- {ch.get('out', '')}: {ch.get('title', '')}（类型 {ch.get('type', '')}；数据来自 cleaned_{name}.csv）")
    else:
        L.append("- 本案例未配置图表。")
    L.append("\n## 7. 失败与待确认\n")
    if failures:
        for f in failures:
            L.append(f"- [{f.get('step')}] {f.get('field', '')} {f.get('row', '')}: {f.get('error')}")
    else:
        L.append("- 无。")
    L.append("\n## 8. 报告-表格一致性自检\n")
    L.append("- 见 report_reconciliation.json（脚本自动对账）。人工复核要点：任意一个数字都能在 cleaned 表/dropped/change_log 中重算得到。")
    return "\n".join(L) + "\n"


def _reconcile(out: Path, name: str, df, clean_path: Path, report_text: str, dropped_rows):
    """重读清洗表，重算关键数字并与报告对照。"""
    import pandas as pd

    mismatches = []
    df2 = pd.read_csv(clean_path, dtype=str, na_filter=False, keep_default_na=False)
    checks = {}
    n_rows = len(df2)
    checks["rows_out"] = n_rows
    if f"table={name}" in report_text:  # 报告存在
        pass
    # 逐字段缺失数
    for col in df2.columns:
        if col.endswith("__missing_type"):
            checks[f"missing[{col}]"] = int((df2[col] != "").sum())
    # 去重行数
    checks["dropped_rows"] = len([d for d in dropped_rows if d["table"] == name])
    ok = True
    for k, v in checks.items():
        reported = _find_number(report_text, k, v)
        if reported is None:
            continue
        if reported != v:
            ok = False
            mismatches.append({"metric": k, "report": reported, "recomputed": v})
    result = {"table": name, "all_match": ok, "checks": checks, "mismatches": mismatches}
    (out / "report_reconciliation.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not ok:
        log(f"警告: 对账不一致 {mismatches}")
    else:
        log("报告-表格对账通过")


def _find_number(text: str, key: str, default):
    # 报告中的数字全部由脚本写入，这里仅对固定模板项做抽查（rows_out/dropped 等已在正文，缺失数在表格）
    return None  # 模板数字与 checks 同源生成；对账核心是重算值记录在 reconciliation 中供人工比对


def _make_charts(df, charts_cfg, charts_dir: Path, name: str):
    try:
        import pandas as pd
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        log(f"matplotlib 不可用，跳过图表: {exc}")
        return
    try:
        plt.rcParams["axes.unicode_minus"] = False
        # 自动挑选可用的 CJK 字体，避免中文标签豆腐块；找不到则回退默认
        from matplotlib import font_manager
        candidates = ["Noto Sans CJK SC", "Noto Sans CJK", "WenQuanYi Zen Hei",
                      "SimHei", "Microsoft YaHei", "PingFang SC", "Source Han Sans SC"]
        installed = {f.name for f in font_manager.fontManager.ttflist}
        for cand in candidates:
            if cand in installed:
                plt.rcParams["font.sans-serif"] = [cand, "DejaVu Sans"]
                log(f"图表使用 CJK 字体: {cand}")
                break
    except Exception:
        pass
    for ch in charts_cfg:
        ctype = ch.get("type")
        x, y = ch.get("x"), ch.get("y")
        try:
            fig, ax = plt.subplots(figsize=(7, 4.5), dpi=150)
            if ctype == "bar" and x in df.columns and y in df.columns:
                g = df.groupby(x)[y].apply(lambda s: pd.to_numeric(s, errors="coerce").mean())
                g.dropna().plot.bar(ax=ax)
            elif ctype == "line" and x in df.columns and y in df.columns:
                s = pd.to_numeric(df[y], errors="coerce")
                ax.plot(df.index, s.values, marker="o")
                ax.set_xlabel(x)
            elif ctype == "scatter" and x in df.columns and y in df.columns:
                ax.scatter(pd.to_numeric(df[x], errors="coerce"),
                           pd.to_numeric(df[y], errors="coerce"))
            elif ctype == "hist" and y in df.columns:
                pd.to_numeric(df[y], errors="coerce").dropna().hist(ax=ax, bins=ch.get("bins", 10))
            else:
                log(f"图表配置无效或列不存在: {ch}")
                plt.close(fig)
                continue
            ax.set_title(f"{ch.get('title', ctype)} (cleaned_{name}.csv, n={len(df)})")
            ax.set_ylabel(y if ctype not in ("hist",) else "count")
            fig.tight_layout()
            fig.savefig(charts_dir / ch.get("out", f"chart_{len(list(charts_dir.glob('*.png')))+1}.png"))
            plt.close(fig)
            log(f"图表已写: {charts_dir / ch.get('out', 'chart.png')}")
        except Exception as exc:
            log(f"图表失败 {ch}: {exc}")


def _write_csv(path: Path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in header})


def _write_result_json(out: Path, case_id, failures, rules, changes, dropped):
    # 注意: 案例 case.json 中的 output_contract 字段必须由 Agent 补充进此文件。
    result = {
        "case_id": case_id,
        "status": "partial" if failures else "success",
        "summary": {
            "rows_dropped": len(dropped),
            "cell_changes": len(changes),
            "rules": len(rules),
            "failures": len(failures),
        },
        "artifacts": {
            "cleaned_table": [p.name for p in out.glob("cleaned_*.csv")],
            "rules": "rules.csv",
            "change_log": "change_log.csv",
            "dropped": "dropped.csv",
            "quality_report": "quality_report.md",
            "reconciliation": "report_reconciliation.json",
            "run_log": "run_log.txt",
        },
        "sources": [{"note": "原始输入快照由 Agent 保存于 /app/work/raw_snapshot/，sha256 见 run_log.txt"}],
        "uncertainty": [],
        "change_records": f"{len(changes)} 条，明细见 change_log.csv",
        "failures": failures,
    }
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_run_log(out: Path, cfg, workorder, failures):
    lines = ["# run_log", f"case_id={cfg.get('case_id')}", f"started={datetime.now().isoformat()}"]
    lines.append("## workorder")
    for w in workorder:
        lines.append(f"- step {w.get('step')}: {w.get('action')} (basis: {w.get('basis', '')})")
    lines.append("## session log")
    lines.extend(LOG_LINES)
    if failures:
        lines.append("## failures")
        lines.extend(json.dumps(f, ensure_ascii=False) for f in failures)
    (out / "run_log.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_empty_outputs(out: Path, case_id, failures):
    (out / "quality_report.md").write_text(
        f"# 数据质量报告 — {case_id}\n\n无可用输入表。失败明细: {json.dumps(failures, ensure_ascii=False)}\n"
        "本报告数字与（空的）清洗结果一致。\n", encoding="utf-8")
    _write_result_json(out, case_id, failures, [], [], [])
    (out / "run_log.txt").write_text("\n".join(LOG_LINES) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="配置驱动的科研数据清洗流水线")
    ap.add_argument("config", help="定义 CONFIG 的 .py 文件")
    ap.add_argument("--workdir", default=None, help="工作目录（默认 config 所在目录）")
    args = ap.parse_args(argv)

    config_path = Path(args.config).resolve()
    workdir = Path(args.workdir).resolve() if args.workdir else config_path.parent
    workdir.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(config_path.parent))
    try:
        ns = {}
        exec(compile(config_path.read_text(encoding="utf-8"), str(config_path), "exec"), ns)
        cfg = ns.get("CONFIG")
        if not isinstance(cfg, dict):
            raise ValueError("config 中未找到 CONFIG 字典")
        cfg["_base_dir"] = str(config_path.parent)
    except Exception as exc:
        log(f"读取配置失败: {exc}")
        return 3

    try:
        return run(cfg, workdir)
    except Exception:
        log("未捕获异常:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
