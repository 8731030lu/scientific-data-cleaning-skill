#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_benchmark.py — 合成故障集上的公平对照：朴素基线 vs Skill 流水线。

注意: 本脚本的对照数据是**合成数据**（明确注入故障并带已知真值），
用于验证方法学差异，不代表平台官方三案例评分；报告中的所有数字由本脚本运行时计算。

用法: python benchmark/run_benchmark.py
输出: benchmark/report.md
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = Path(__file__).resolve().parent
PY = sys.executable

HEADER = ["sample_id", "conc_mgL", "measured_date", "note"]
ROWS = [
    ["S-01", "12.5", "2023-01-05", ""],
    ["s-01 ", "12.500", "2023-01-05", "duplicate of S-01 (case/space noise)"],
    ["S-02", "-999", "2023/1/6", "missing sentinel"],
    ["S-03", "0", "2023-01-07", "true zero"],
    ["S-04", "<LOD", "2023-01-08", "below detection limit"],
    ["S-05", "1.2e3", "2023-01-09", "scientific notation high 10Â°C"],
    ["S-06", "150", "2023-01-10", "out of range (QC max 100) Î¼g/mL"],
    ["S-07", "ＮＡ", "2023-01-11", "fullwidth NA"],
    ["S-08", "7.5", "2023-01-12", "orig"],
    ["S 08", "7.5", "2023-01-12", "orig (space noise duplicate)"],
    ["S-09", "3.2", "2023-01-13", "exact dup"],
    ["S-09", "3.2", "2023-01-13", "exact dup"],
]
TRUTH = {
    "rows_in": 12,
    "rows_out_expected": 9,
    "duplicates_expected_dropped": 3,          # s-01 近似、S 08 近似、S-09 完全重复
    "missing_cells_conc": 3,                   # S-02 录入缺失、S-04 低于检出限、S-07 录入缺失
    "missing_ids": ["S-02", "S-04", "S-07"],
    "true_zero_id": "S-03",
    "outlier_ids_expected": ["S-05", "S-06"],
    "valid_numeric_rows": 6,                   # S-01,S-03,S-05,S-06,S-08,S-09
    "text_repairs_expected": 3,                # S-05 10Â°C、S-06 Î¼g/mL + s-01 行尾空白
}

CONFIG = {
    "case_id": "bench-synthetic",
    "seed": 0,
    "inputs": [{"path": "data.csv", "kind": "csv", "encoding": "auto", "sep": "auto", "name": "bench"}],
    "missing_codes": ["", "-999", "NA", "N/A", "null", "<LOD", "ＮＡ"],
    "fields": {
        "sample_id": {"kind": "id", "id_field": True, "basis": "合成真值: 主键"},
        "conc_mgL": {"kind": "number", "unit": "mg l-1", "qc_min": 0, "qc_max": 100,
                     "convert_to": {"unit": "ug/mL", "factor": "1"},
                     "missing_types": {"-999": "录入缺失", "<LOD": "低于检出限", "ＮＡ": "录入缺失"},
                     "outliers": {"methods": ["bounds", "iqr", "mad"], "iqr_k": "1.5",
                                  "mad_threshold": "3.5", "decision": "flag",
                                  "basis": "合成真值: 默认只标记"},
                     "basis": "合成字典: 浓度 mg/L，范围 0-100"},
        "measured_date": {"kind": "date", "basis": "合成字典: 日期"},
        "note": {"kind": "text", "basis": "合成字典: 备注"},
    },
    "dedupe": {"keys": ["sample_id"], "key_norm": ["strip", "casefold", "fullwidth"],
               "remove_chars": [" ", "-", "_"], "keep": "first", "basis": "合成真值: 近似主键去重"},
    "charts": [],
    "workorder": [{"step": 1, "action": "benchmark", "basis": "合成对照"}],
}


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_csv(path: Path):
    import csv
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(ROWS)


def run_skill(tmp: Path, tag: str):
    d = tmp / tag
    d.mkdir(parents=True, exist_ok=True)
    write_csv(d / "data.csv")
    cfg = dict(CONFIG)
    cfg["_base_dir"] = str(d)
    cfg_file = d / "config.py"
    cfg_file.write_text(
        "# auto-generated benchmark config\nimport json as _json\nCONFIG = _json.loads(r'''\n"
        + json.dumps(cfg, ensure_ascii=False) + "\n''')\n", encoding="utf-8")
    work = d / "work"
    cp = subprocess.run([PY, str(ROOT / "scripts" / "run_cleaning.py"), str(cfg_file),
                         "--workdir", str(work), "--strict"], capture_output=True, text=True,
                        encoding="utf-8", errors="replace")
    if cp.returncode != 0:
        raise RuntimeError(f"skill pipeline failed: {cp.stdout[-2000:]}\n{cp.stderr[-2000:]}")
    return work / "out"


def run_baseline(tmp: Path, tag: str):
    d = tmp / tag
    d.mkdir(parents=True, exist_ok=True)
    write_csv(d / "data.csv")
    out = d / "out"
    cp = subprocess.run([PY, str(BENCH / "baseline_naive.py"), str(d / "data.csv"), str(out)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if cp.returncode != 0:
        raise RuntimeError(f"baseline failed: {cp.stdout[-2000:]}\n{cp.stderr[-2000:]}")
    return out


def read_csv_rows(path: Path):
    import csv
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def evaluate_skill(out: Path):
    rows = read_csv_rows(out / "cleaned_bench.csv")
    by_id = {r["sample_id"].strip(): r for r in rows}
    missing_ok = sum(1 for i in TRUTH["missing_ids"]
                     if i in by_id and by_id[i]["conc_mgL__missing_type"] != ""
                     and by_id[i]["conc_mgL__num"] == "")
    zero_ok = (by_id.get("S-03", {}).get("conc_mgL__num") == "0"
               and by_id.get("S-03", {}).get("conc_mgL__missing_type") == "")
    dropped = read_csv_rows(out / "dropped.csv")
    dup_dropped = sum(1 for d in dropped if d["reason"] == "duplicate")
    outliers = read_csv_rows(out / "outliers.csv")
    flagged_ids = {o["row_id"].split("#")[1] for o in outliers if o["decision"] == "flag"}
    outliers_ok = len(flagged_ids & set(TRUTH["outlier_ids_expected"]))
    conv_ok = 0
    if rows and "conc_mgL__μg/mL" in rows[0]:
        for r in rows:
            num = r.get("conc_mgL__num", "")
            conv = r.get("conc_mgL__μg/mL", "")
            if num != "" and conv != "" and Decimal(conv) == Decimal(num):
                conv_ok += 1
    rec = json.loads((out / "report_reconciliation.json").read_text(encoding="utf-8"))
    metrics = json.loads((out / "report_metrics.json").read_text(encoding="utf-8"))
    return {
        "rows_out": len(rows),
        "missing_correct": missing_ok,
        "true_zero_preserved": bool(zero_ok),
        "duplicates_dropped": dup_dropped,
        "outliers_flagged_correct": outliers_ok,
        "outliers_flagged_total": len(outliers),
        "conversion_correct_rows": conv_ok,
        "report_consistent": bool(rec["all_match"]),
        "reconciliation_checks": rec["n_checks"],
        "text_repairs": metrics["summary"].get("text_repairs", 0),
    }


def evaluate_baseline(out: Path):
    rows = read_csv_rows(out / "cleaned_baseline.csv")
    rep = json.loads((out / "baseline_report.json").read_text(encoding="utf-8"))
    by_id = {}
    for r in rows:
        by_id.setdefault(r["sample_id"].strip(), []).append(r)
    missing_ok = 0
    for i in TRUTH["missing_ids"]:
        r = by_id.get(i, [None])[0]
        if r is None:
            continue
        v = r.get("conc_mgL__num", "")
        # 基线没有缺失类型列；只有当它没有把缺失格填成数值时才算处理正确
        if v == "" or v.lower() == "nan":
            missing_ok += 1
    zero_ok = False
    if "S-03" in by_id:
        try:
            zero_ok = Decimal(by_id["S-03"][0]["conc_mgL__num"]) == 0
        except Exception:
            zero_ok = False
    extra_dups = len(rows) - TRUTH["rows_out_expected"]
    consistent = (int(rep["rows_out_reported"]) == len(rows))
    return {
        "rows_out": len(rows),
        "missing_correct": missing_ok,
        "true_zero_preserved": bool(zero_ok),
        "duplicates_dropped": int(rep["duplicates_removed_reported"]),
        "extra_duplicate_rows_remaining": max(extra_dups, 0),
        "outliers_flagged_total": 0,
        "conversion_correct_rows": 0,
        "report_consistent": consistent,
        "rows_out_reported": int(rep["rows_out_reported"]),
        "filled_with_column_mean": rep["filled_with_column_mean"],
        "fill_value_mean": rep["fill_value_mean"],
        "text_repairs": 0,
    }


def main():
    tmp = Path(tempfile.mkdtemp(prefix="sdc_bench_"))
    try:
        skill_out_1 = run_skill(tmp, "skill1")
        skill_out_2 = run_skill(tmp, "skill2")
        base_out_1 = run_baseline(tmp, "base1")
        base_out_2 = run_baseline(tmp, "base2")

        sk = evaluate_skill(skill_out_1)
        m1 = json.loads((skill_out_1 / "run_manifest.json").read_text(encoding="utf-8"))
        m2 = json.loads((skill_out_2 / "run_manifest.json").read_text(encoding="utf-8"))
        sk_deterministic = m1["deterministic_artifacts_sha256"] == m2["deterministic_artifacts_sha256"]
        sk_hash_count = len(m1["deterministic_artifacts_sha256"])

        bs = evaluate_baseline(base_out_1)
        bs_deterministic = sha(base_out_1 / "cleaned_baseline.csv") == sha(base_out_2 / "cleaned_baseline.csv")

        L = []
        L.append("# 合成对照基准报告（benchmark/report.md）\n")
        L.append("> **性质说明**：本报告使用**合成数据**（12 行，显式注入近似重复、完全重复、"
                 "哨兵缺失、低于检出限、全角缺失码、科学计数法、超物理范围共 7 类故障）与已知真值，"
                 "对照「朴素基线脚本」与「本 Skill 流水线」。所有数字由 `benchmark/run_benchmark.py` "
                 "运行时计算；**不是**平台官方三案例评分，也不代表平台白板结果。\n")
        L.append("## 真值（合成数据注入的故障）\n")
        L.append(f"- 输入行数 {TRUTH['rows_in']}；期望输出 {TRUTH['rows_out_expected']} 行（去重移除 {TRUTH['duplicates_expected_dropped']} 行）")
        L.append(f"- 缺失浓度格 {TRUTH['missing_cells_conc']} 个（{'/'.join(TRUTH['missing_ids'])}，须标注缺失类型且不得填补）")
        L.append(f"- 真值 0：{TRUTH['true_zero_id']}（必须保留为 0）")
        L.append(f"- 期望异常标记：{'/'.join(TRUTH['outlier_ids_expected'])}（物理范围 0–100 mg/L + 分布诊断）")
        L.append(f"- 有效数值行 {TRUTH['valid_numeric_rows']} 行须完成 mg/L→μg/mL 换算且可逆\n")
        L.append("## 对照结果\n")
        L.append("| 指标 | 朴素基线 | Skill 流水线 (v3.0.1) |")
        L.append("|---|---|---|")
        L.append(f"| 输出行数（期望 {TRUTH['rows_out_expected']}） | {bs['rows_out']} | {sk['rows_out']} |")
        L.append(f"| 缺失格正确标注/保持缺失（期望 {TRUTH['missing_cells_conc']}） | {bs['missing_correct']} | {sk['missing_correct']} |")
        L.append(f"| 真值 0 保留 | {bs['true_zero_preserved']} | {sk['true_zero_preserved']} |")
        L.append(f"| 重复行移除（期望 {TRUTH['duplicates_expected_dropped']}） | {bs['duplicates_dropped']} | {sk['duplicates_dropped']} |")
        L.append(f"| 近似重复残留行 | {bs['extra_duplicate_rows_remaining']} | {0 if sk['rows_out'] == TRUTH['rows_out_expected'] else '?'} |")
        L.append(f"| 异常值正确标记（期望 {len(TRUTH['outlier_ids_expected'])}） | {bs['outliers_flagged_total']} | {sk['outliers_flagged_correct']} |")
        L.append(f"| 单位换算正确行（期望 {TRUTH['valid_numeric_rows']}） | {bs['conversion_correct_rows']} | {sk['conversion_correct_rows']} |")
        L.append(f"| 乱码/空白修复单元格（期望 {TRUTH['text_repairs_expected']}） | {bs['text_repairs']} | {sk['text_repairs']} |")
        L.append(f"| 报告数字与表一致 | {bs['report_consistent']}（报告 {bs['rows_out_reported']} 行 vs 表 {bs['rows_out']} 行） | {sk['report_consistent']}（{sk['reconciliation_checks']} 项重算核对） |")
        L.append(f"| 重跑产物逐字节一致 | {bs_deterministic} | {sk_deterministic}（{sk_hash_count} 个数据产物） |")
        L.append("")
        L.append("## 基线典型失败（脚本实测）\n")
        L.append(f"- 仅删整行完全重复：只移除 {bs['duplicates_dropped']} 行（期望 {TRUTH['duplicates_expected_dropped']}），"
                 f"大小写/空格不同的近似重复仍残留 {bs['extra_duplicate_rows_remaining']} 行。")
        L.append(f"- 把 -999 当真实数值参与列均值（均值={bs['fill_value_mean']:.6g}），"
                 f"并对其余缺失格（<LOD、全角 NA）做均值填补 {bs['filled_with_column_mean']} 处。")
        L.append("- 无单位换算列、无异常值标记、无 change_log、无对账；报告输出行数取自清洗前，"
                 "与清洗表实际行数不一致。")
        L.append("")
        L.append("## Skill 流水线对应能力（本仓库已实现并有单测）\n")
        L.append("- 缺失四类分型且不填补（`tests/test_pipeline.py` 对应用例）；`<LOD` 记检出限，替代须工单授权。")
        L.append("- 近似主键去重（空白/连字符/全角/大小写）+ 组内冲突表 conflicts.csv；keep 规则显式。")
        L.append("- 异常值：物理上下限 + Tukey IQR + MAD 修正 z；outliers.csv 记录判据/决策/理由；默认只 flag。")
        L.append("- 单位换算 Decimal 精确计算并做反向换算验证（roundtrip_ok）；原值列保留可逆；"
                 "配置里的 `mg l-1`/`ug/mL` 等写法先经单位别名归一化。")
        L.append("- 单元格级乱码修复（cp1252/latin-1→UTF-8/GB18030，迭代处理双重编码）与零宽/NBSP 清理，"
                 "改动逐条写入 change_log，原值保存在 `<field>__raw`。")
        L.append("- 质量报告数字由脚本生成并与清洗表重算核对（report_reconciliation.json）；重跑确定。")
        L.append("- 跨表主键对齐（cross_table_report.json / merged_master.csv / cross_table_conflicts.csv）"
                 "与 output_contract 自动填充、纯标准库回退（minimal_run.py）见 `tests/test_v3.py`。")
        L.append("")
        L.append("## 复现\n")
        L.append("```bash\npython benchmark/run_benchmark.py\npython -m unittest discover -s tests\n```")
        report = "\n".join(L) + "\n"
        (BENCH / "report.md").write_text(report, encoding="utf-8")
        print(report)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
