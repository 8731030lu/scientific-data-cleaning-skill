#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""baseline_naive.py — 典型"朴素基线"清洗脚本（仅用于 benchmark 对照，不是推荐做法）。

模拟基础 Agent 的常见做法:
  - 不做编码判定/分隔符探测（直接按 UTF-8 逗号读）
  - 只按整行字符串完全相等去重（近似重复留在表里）
  - 把 -999 当真实数值；把 <LOD / 全角 NA 强制转成 NaN 后用列均值填补
  - 不做单位换算、不做异常值标记、不写逐单元格改动日志
  - 质量报告中的 rows_out 取自清洗前原始行数（与清洗表实际行数不一致）

用法: python baseline_naive.py <input.csv> <out_dir>
输出: <out_dir>/cleaned_baseline.csv, baseline_report.json, quality_report_baseline.md
"""
import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: python baseline_naive.py <input.csv> <out_dir>")
        return 2
    import pandas as pd

    inp, outp = Path(argv[0]), Path(argv[1])
    outp.mkdir(parents=True, exist_ok=True)
    raw = pd.read_csv(inp, dtype=str, na_filter=False, keep_default_na=False)
    n_raw = len(raw)
    df = raw.drop_duplicates().reset_index(drop=True)  # 仅整行完全相等
    n_after_dedupe = len(df)
    col = "conc_mgL"
    s = pd.to_numeric(df[col], errors="coerce") if col in df.columns else pd.Series([], dtype=float)
    n_nan = int(s.isna().sum())
    mean_val = float(s.mean()) if len(s) else float("nan")  # -999 被当作真实值参与均值
    s = s.fillna(mean_val)
    if col in df.columns:
        df[col + "__num"] = s.astype(str)
    df.to_csv(outp / "cleaned_baseline.csv", index=False, encoding="utf-8")
    rep = {
        "rows_in": n_raw,
        "rows_out_reported": n_raw,          # 取自清洗前，未随 drop_duplicates 更新
        "duplicates_removed_reported": n_raw - n_after_dedupe,
        "filled_with_column_mean": n_nan,
        "fill_value_mean": mean_val,
        "method": "naive baseline: exact drop_duplicates + column-mean fill; no encoding/unit/outlier handling",
    }
    (outp / "baseline_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    (outp / "quality_report_baseline.md").write_text(
        f"# 基线质量报告（朴素基线）\n\n- 输入行数: {n_raw}\n- 输出行数: {n_raw}\n"
        f"- 移除完全重复行: {n_raw - n_after_dedupe}\n- 用列均值填补缺失: {n_nan} 处（均值={mean_val:.6g}）\n",
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
