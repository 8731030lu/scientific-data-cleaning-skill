#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""suggest_config.py — 按数据表头 + 数据字典文本推断字段级清洗规则（CONFIG 草稿）。

用法:
    python suggest_config.py data.csv [--dictionary dict.md] [--case-id mycase] [--out config_suggested.py]

输出 CONFIG 草稿（python 文本），每条规则附 basis="字典 L<行号>: <原文摘录>"，
便于人工核对；未能推断的项保持保守默认并标 TODO。草稿不直接执行，须 Agent 按字典核对。

推断规则（启发式，可被人工覆盖）:
  - kind: 列名含 id/编号/sample/样品/code -> id；含 date/time/日期/时间 -> date；
          非空值中数值可解析比例 >= 0.6 -> number；其余 text
  - unit: 字典行中的常见单位 token（mg/L、μg/mL、%、°C 等）
  - qc_min/qc_max: 字典行中的范围写法（0-100、0~100、0 至 100）
  - convert_to.unit: “换算为/换算成/转换为/convert to” 之后的目标单位（factor 需人工确认）
  - missing_codes: 字典全文扫描 -999/NA/<LOD/ND/未检出 等记号
"""
import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

UNIT_RE = re.compile(
    r"(mg/L|μg/mL|µg/mL|ug/mL|ng/mL|g/L|mg/kg|μg/kg|µg/kg|μmol/L|µmol/L|umol/L|mmol/L|mol/L|"
    r"nmol/L|ppm|ppb|μM|µM|uM|mM|nm|μm|µm|um|mm|cm|mL|μL|µL|uL|L|mg|μg|µg|ug|g|kg|%|°C|℃)")
RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|~|～|到|至)\s*(\d+(?:\.\d+)?)")
CONVERT_RE = re.compile(r"(?:换算为|换算成|转换为|转成|convert(?:ed)?\s+to)\s*[:：]?\s*([A-Za-zμµ%/°℃]+(?:\s*/\s*[A-Za-z]+)?)")
MISSING_TOKENS = ["-9999", "-999", "<LOD", "<LOQ", "<DL", "N/A", "NA", "NULL", "null", "None", "ND", "未检出", "低于检出限", "BDL"]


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


def suggest(csv_path: Path, dict_path: Path = None, case_id: str = None):
    with open(csv_path, newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError("CSV 为空")
    header = [h.strip() for h in rows[0]]
    data = rows[1:51]
    lines = parse_dictionary(dict_path)
    fields = {}
    warnings = []
    for ci, col in enumerate(header):
        vals = [r[ci] if ci < len(r) else "" for r in data]
        kind = infer_kind(col, vals)
        hit_lines = [(i + 1, ln.strip()) for i, ln in enumerate(lines)
                     if col and col.lower() in ln.lower()]
        basis_lines = [f"L{n}: {ln[:120]}" for n, ln in hit_lines]
        fc = {"kind": kind}
        if kind == "id":
            fc["id_field"] = True
        if kind == "number":
            fc["unit"] = ""
            unit_found = None
            rng_found = None
            conv_found = None
            for n, ln in hit_lines:
                if unit_found is None:
                    # 先去掉列名本身（如 conc_mgL 内含 "mg"），避免误匹配列名中的单位字串
                    ln_for_unit = ln.replace(col, " ")
                    m = UNIT_RE.search(ln_for_unit)
                    if m:
                        unit_found = (m.group(1), n, ln[:120])
                if rng_found is None:
                    m = RANGE_RE.search(ln)
                    if m:
                        rng_found = (m.group(1), m.group(2), n, ln[:120])
                if conv_found is None:
                    m = CONVERT_RE.search(ln)
                    if m:
                        conv_found = (m.group(1).replace(" ", ""), n, ln[:120])
            if unit_found:
                fc["unit"] = unit_found[0]
                basis_lines.append(f"L{unit_found[1]}(unit): {unit_found[2]}")
            else:
                fc["unit"] = "unknown"
            if rng_found:
                fc["qc_min"] = rng_found[0]
                fc["qc_max"] = rng_found[1]
                basis_lines.append(f"L{rng_found[2]}(range): {rng_found[3]}")
            if conv_found:
                fc["convert_to"] = {"unit": conv_found[0], "factor": "1"}
                basis_lines.append(f"L{conv_found[1]}(convert_to): {conv_found[2]}  # TODO 人工核对因子/方向")
            fc["outliers"] = {"methods": ["bounds", "iqr", "mad"], "decision": "flag"}
        fc["basis"] = " | ".join(basis_lines) if basis_lines else "未在字典中找到该列，按表头启发式推断（TODO 人工核对）"
        if not basis_lines:
            warnings.append(f"列 {col} 未在字典中找到对应行")
        fields[col] = fc
    missing = [""]
    if dict_path and dict_path.exists():
        text = "\n".join(lines)
        for tok in MISSING_TOKENS:
            if tok in text and tok not in missing:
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
            "CONFIG = _json.loads(r'''\n" + __import__("json").dumps(cfg, ensure_ascii=False, indent=2) + "\n''')\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="按数据字典推断字段级清洗规则（CONFIG 草稿）")
    ap.add_argument("csv", help="数据表 CSV 路径")
    ap.add_argument("--dictionary", default=None, help="数据字典文本/markdown 路径")
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--out", default=None, help="输出 CONFIG 草稿路径（默认打印到 stdout）")
    args = ap.parse_args(argv)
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
