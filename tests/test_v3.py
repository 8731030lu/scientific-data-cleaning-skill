# -*- coding: utf-8 -*-
"""tests/test_v3.py — v3 能力回归：乱码修复、单位别名、--auto、跨表对齐、output_contract、标准库回退。"""
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import minimal_run  # noqa: E402
import run_cleaning as rc  # noqa: E402
import verify_evidence  # noqa: E402


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write_text(p, text):
    Path(p).write_text(text, encoding="utf-8")


def make_auto_case(base: Path):
    case = base / "case_auto"
    case.mkdir(parents=True, exist_ok=True)
    write_text(case / "case.json", json.dumps({
        "case_id": "auto-demo",
        "output_contract": {
            "case_id": "案例编号",
            "cleaned_table": "清洗后的主表文件名",
            "quality_report": "数据质量报告路径",
            "summary": "关键清洗计数汇总",
            "outliers": "异常值明细文件",
            "cross_table_report": "跨表一致性报告",
            "reconciliation": "报告-表格对账结果",
            "case_status": "success 或 partial",
            "reviewer_note": "人工复核备注（自动模式不应臆造）",
        },
    }, ensure_ascii=False, indent=2))
    write_text(case / "dictionary.md", """# 数据字典与清洗工单
缺失码: -999, <LOD, ND, 空字符串；不得填补缺失或无效源值。

## table_a 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L
measured_date: 测量日期（YYYY-MM-DD）
note: 备注文本

## table_b 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 ng/mL；QC 范围 0-100000 ng/mL
measured_date: 测量日期
note: 备注文本
""")
    write_text(case / "table_a.csv", """sample_id,conc,measured_date,note
S-01,2.5,2024-03-01,ok
S-02,0.8,2024-03-02,ok
S-03,<LOD,2024-03-03,below
S-04,150,2024-03-04,qc high
S-05,2.5,2024-03-05,ok
S-05 ,2.5,2024-03-05,ok extra
S-06,1.2,2024-03-06,Î¼g/mL
""")
    write_text(case / "table_b.csv", """sample_id,conc,measured_date,note
S-01,2500,2024-03-01,ok
S-02,900,2024-03-02,ok
S-03,,2024-03-03,missing
S-04,150000,2024-03-04,qc high
S-07,1.5,2024-03-07,10Â°C
""")
    return case


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sdc_v3_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))


class TestTextAndUnits(Base):
    def test_mojibake_repair(self):
        cases = {"Î¼g/mL": "μg/mL", "Ã©": "é", "ä¸­æ–‡": "中文", "ÖÐÎÄ": "中文",
                 "10Â°C": "10°C", "â€“": "–", "ÃƒÂ©": "é"}
        for raw, exp in cases.items():
            got, ev = rc.repair_mojibake(raw)
            self.assertEqual(got, exp, raw)
            self.assertIsNotNone(ev, raw)
        # 合法拉丁文本/纯 ASCII 不得误修
        self.assertEqual(rc.repair_mojibake("Müller"), ("Müller", None))
        self.assertEqual(rc.repair_mojibake("café"), ("café", None))
        self.assertEqual(rc.repair_mojibake("mg/L"), ("mg/L", None))

    def test_sanitize_text(self):
        self.assertEqual(rc.sanitize_text(" a\u00a0b\u200bc "), "a bc")
        self.assertEqual(rc.sanitize_text("\ufeffS-01\u3000"), "S-01")

    def test_unit_aliases(self):
        cases = {"mg l-1": "mg/L", "mg L−1": "mg/L", "mg·L⁻¹": "mg/L", "mg・L-1": "mg/L",
                 "ug/mL": "μg/mL", "µg/mL": "μg/mL", "ug ml-1": "μg/mL", "ug/l": "μg/L",
                 "℃": "°C", "uM": "μM"}
        for raw, exp in cases.items():
            self.assertEqual(rc.canonical_unit(raw), exp, raw)
        self.assertEqual(rc.canonical_unit("furlong"), "furlong")
        self.assertEqual(rc.canonicalize_units_in_text("12.5 mg l-1"), "12.5 mg/L")
        self.assertEqual(rc.unit_conversion_factor("ng/mL", "mg/L"), Decimal("0.001"))
        self.assertEqual(rc.unit_conversion_factor("ug/mL", "μg/mL"), Decimal("1"))
        # 量纲扩展与 mm/mM 消歧
        self.assertEqual(rc.canonical_unit("mm"), "mm")
        self.assertEqual(rc.canonical_unit("mM"), "mM")
        self.assertEqual(rc.canonical_unit("mL min-1"), "mL/min")
        self.assertEqual(rc.unit_conversion_factor("mM", "μM"), Decimal("1000"))
        self.assertEqual(rc.unit_conversion_factor("mmol/L", "mol/L"), Decimal("0.001"))
        self.assertEqual(rc.unit_conversion_factor("mg", "g"), Decimal("0.001"))
        self.assertEqual(rc.unit_conversion_factor("mL", "L"), Decimal("0.001"))
        self.assertEqual(rc.unit_conversion_factor("mm", "cm"), Decimal("0.1"))
        self.assertEqual(rc.unit_conversion_factor("%", "ppm"), Decimal("10000"))
        self.assertIsNone(rc.unit_conversion_factor("mg/L", "mg/kg"))  # 不同量纲拒绝换算
        self.assertEqual(rc.unit_conversion_factor("mL/min", "L/min"), Decimal("0.001"))
        self.assertEqual(rc.unit_conversion_factor("h", "min"), Decimal("60"))
        self.assertEqual(rc.unit_conversion_factor("CFU/mL", "CFU/L"), Decimal("1000"))
        self.assertEqual(rc.unit_conversion_factor("copies/mL", "copies/L"), Decimal("1000"))
        self.assertIsNone(rc.unit_conversion_factor("CFU/mL", "copies/mL"))  # 不同分析物拒绝换算

    def test_key_norm_units_groups_spellings(self):
        flags = ["strip", "casefold", "fullwidth", "units"]
        a = rc.normalize_key("12.5 mg l-1", flags, [" ", "-", "_"])
        b = rc.normalize_key("12.5 mg/L", flags, [" ", "-", "_"])
        self.assertEqual(a, b)

    def test_table_field_merge(self):
        fields = {"conc": {"kind": "number", "unit": "mg/L", "qc_min": "0", "qc_max": "100",
                           "convert_to": {"unit": "mg/L", "factor": "1"}}}
        cfg = {"table_fields": {"b": {"conc": {"unit": "ng/mL", "qc_max": "100000",
                                               "convert_to": {"unit": "mg/L", "factor": "0.001"}}}}}
        merged = rc._merged_fields_for_table(fields, cfg, "b")
        self.assertEqual(merged["conc"]["unit"], "ng/mL")
        self.assertEqual(merged["conc"]["qc_max"], "100000")
        self.assertEqual(merged["conc"]["convert_to"], {"unit": "mg/L", "factor": "0.001"})
        self.assertEqual(merged["conc"]["qc_min"], "0")  # 深合并保留未覆盖键
        self.assertEqual(rc._merged_fields_for_table(fields, cfg, "a")["conc"]["unit"], "mg/L")

    def test_text_repair_unit_alias_end_to_end(self):
        d = self.tmp / "enc"
        d.mkdir()
        write_text(d / "data.csv", "sample_id,conc,note\nS-01,12.5,Î¼g/mL\nS-02 ,5,10Â°C\u200b\n")
        write_text(d / "config.py", """
CONFIG = {
  "case_id": "enc-demo",
  "inputs": [{"path": "data.csv", "kind": "csv", "name": "data"}],
  "missing_codes": [""],
  "fields": {
    "sample_id": {"kind": "id", "id_field": True},
    "conc": {"kind": "number", "unit": "ug/mL", "qc_min": "0", "qc_max": "100",
             "convert_to": {"unit": "mg/L", "factor": "0.001"},
             "outliers": {"methods": ["bounds"], "decision": "flag"}},
    "note": {"kind": "text"}
  },
  "dedupe": {"keys": ["sample_id"], "key_norm": ["strip", "casefold", "fullwidth", "units"],
             "remove_chars": [" ", "-", "_"], "keep": "most_complete"},
  "charts": []
}
""")
        wk = self.tmp / "enc_work"
        code = rc.main([str(d / "config.py"), "--workdir", str(wk), "--strict"])
        self.assertEqual(code, 0)
        out = wk / "out"
        with open(out / "cleaned_data.csv", newline="", encoding="utf-8") as f:
            rows = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(rows["S-01"]["note"], "μg/mL")
        self.assertEqual(rows["S-02"]["note"], "10°C")
        self.assertEqual(rows["S-01"]["conc__mg/L"], "0.0125")
        self.assertIn("note__raw", rows["S-01"])
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["case_id"], "enc-demo")
        self.assertEqual(m["summary"]["text_repairs"], 3)
        cf = m["tables"]["data"]["fields"]["conc"]
        self.assertEqual(cf["conversions"]["from_unit"], "μg/mL")
        self.assertEqual(cf["conversions"]["to_unit"], "mg/L")
        self.assertTrue(cf["conversions"]["roundtrip_ok"])
        actions = list(csv.DictReader((out / "change_log.csv").read_text(encoding="utf-8").splitlines()))
        self.assertEqual(sum(1 for a in actions if a["action"] == "encoding_repair"), 2)
        self.assertEqual(sum(1 for a in actions if a["action"] == "whitespace_normalize"), 1)
        rules = list(csv.DictReader((out / "rules.csv").read_text(encoding="utf-8").splitlines()))
        self.assertTrue(any(r["action"] == "unit_alias_normalize" and r["field"] == "conc" for r in rules))


class TestAutoAndCrossTable(Base):
    def test_auto_case_pipeline_contract_and_cross_table(self):
        case = make_auto_case(self.tmp)
        wk, out = self.tmp / "wk", self.tmp / "out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        res = read_json(out / "result.json")
        self.assertEqual(res["case_id"], "auto-demo")
        oc = res["output_contract"]
        self.assertIn("case_id", oc["present"])
        self.assertIn("cleaned_table", oc["auto_filled"])
        self.assertIn("cross_table_report", oc["auto_filled"])
        self.assertEqual(oc["unresolved"], ["reviewer_note"])  # 不臆造未知字段
        self.assertIsNone(res["reviewer_note"])
        self.assertEqual(res["artifacts"]["cross_table"]["report"], "cross_table_report.json")
        self.assertTrue((wk / "auto_config.json").exists())
        self.assertTrue((out / "output_contract_check.json").exists())

        with open(out / "cleaned_table_a.csv", newline="", encoding="utf-8") as f:
            ra = list(csv.DictReader(f))
        with open(out / "cleaned_table_b.csv", newline="", encoding="utf-8") as f:
            rb = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(len(ra), 6)          # S-05 近似重复成组去重
        self.assertEqual(len(rb), 5)
        self.assertEqual(rb["S-01"]["conc__mg/L"], "2.5")   # 2500 ng/mL -> 2.5 mg/L
        self.assertEqual(rb["S-04"]["conc__mg/L"], "150")
        self.assertEqual(rb["S-07"]["note"], "10°C")
        notes = {r["sample_id"]: r["note"] for r in ra}
        self.assertEqual(notes["S-06"], "μg/mL")

        ct = read_json(out / "cross_table_report.json")
        self.assertEqual(ct["keys_total_unique"], 7)
        self.assertEqual(ct["keys_in_multiple_tables"], 4)
        self.assertEqual(ct["canonical_units"], {"conc": "mg/L"})
        self.assertEqual(ct["comparisons"]["conc"], {"match": 2, "mismatch": 1, "partial_missing": 0})
        self.assertEqual(ct["comparisons"]["measured_date"]["match"], 4)
        self.assertEqual(ct["conflicts_total"], 2)
        confs = list(csv.DictReader(open(out / "cross_table_conflicts.csv", encoding="utf-8")))
        self.assertTrue(any(c["key"] == "s02" and c["field"] == "conc" for c in confs))
        merged = list(csv.DictReader(open(out / "merged_master.csv", encoding="utf-8")))
        self.assertEqual(len(merged), 7)
        self.assertIn("conc__canonical", merged[0])

        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["summary"]["rows_in"], 12)
        self.assertEqual(m["summary"]["rows_out"], 11)
        self.assertEqual(m["summary"]["duplicates_dropped"], 1)
        self.assertEqual(m["summary"]["text_repairs"], 3)
        self.assertEqual(m["summary"]["cross_table_conflicts"], 2)
        self.assertEqual(m["tables"]["table_b"]["fields"]["conc"]["conversions"]["factor"], "0.001")
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])
        self.assertTrue(verify_evidence.verify(out)["all_ok"])

        # 确定性：两次运行（不同 workdir/out）确定性产物逐字节一致
        wk2, out2 = self.tmp / "wk2", self.tmp / "out2"
        self.assertEqual(rc.main(["--auto", str(case), "--workdir", str(wk2), "--out", str(out2), "--strict"]), 0)
        for rel in ("cleaned_table_a.csv", "cleaned_table_b.csv", "cross_table_report.json",
                    "merged_master.csv", "quality_report.md", "report_metrics.json",
                    "report_reconciliation.json"):
            self.assertEqual(rc.sha256(out / rel), rc.sha256(out2 / rel), rel)

    def test_auto_contract_without_case_json_still_runs(self):
        case = make_auto_case(self.tmp)
        (case / "case.json").unlink()
        wk, out = self.tmp / "wk_nocase", self.tmp / "out_nocase"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        self.assertEqual(read_json(out / "result.json")["case_id"], "case_auto")
        self.assertFalse((out / "output_contract_check.json").exists())

    def test_minimal_stdlib_fallback(self):
        case = make_auto_case(self.tmp)
        wk, out = self.tmp / "mwk", self.tmp / "mout"
        code = minimal_run.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["engine"], "minimal_run (stdlib)")
        self.assertEqual(m["summary"]["rows_in"], 12)
        self.assertEqual(m["summary"]["rows_out"], 11)
        self.assertEqual(m["summary"]["missing_cells"], 2)
        self.assertEqual(m["summary"]["text_repairs"], 3)
        self.assertEqual(m["summary"]["duplicates_dropped"], 1)
        self.assertEqual(m["summary"]["cross_table_conflicts"], 2)
        self.assertEqual(m["summary"]["outliers_flagged"], 2)
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])
        self.assertTrue(verify_evidence.verify(out)["all_ok"])
        with open(out / "cleaned_table_b.csv", newline="", encoding="utf-8") as f:
            rb = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(rb["S-01"]["conc__mg/L"], "2.5")
        self.assertEqual(rb["S-07"]["note"], "10°C")
        oc = read_json(out / "result.json")["output_contract"]
        self.assertEqual(oc["unresolved"], ["reviewer_note"])
        ct = read_json(out / "cross_table_report.json")
        self.assertEqual(ct["comparisons"]["conc"], {"match": 2, "mismatch": 1, "partial_missing": 0})
        # 真无 pandas 环境：python -S 启动子进程（不加载 site-packages）走纯标准库路径
        out_s = self.tmp / "mout_S"
        cp = subprocess.run([sys.executable, "-S", str(ROOT / "scripts" / "minimal_run.py"),
                             "--auto", str(case), "--workdir", str(self.tmp / "mwk_S"),
                             "--out", str(out_s), "--strict"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stdout[-1500:] + cp.stderr[-1500:])
        self.assertTrue(read_json(out_s / "report_reconciliation.json")["all_match"])
        self.assertEqual(read_json(out_s / "report_metrics.json")["summary"]["rows_out"], 11)
        self.assertTrue(verify_evidence.verify(out_s)["all_ok"])


class TestRehearsalCases(Base):
    """贴近题面的合成彩排：三表不同单位、GBK/UTF-16 文件、内嵌字典 + required_outputs/id 回退。"""

    def test_three_tables_mixed_units_and_conflict(self):
        case = self.tmp / "tri"
        case.mkdir()
        write_text(case / "case.json", json.dumps({
            "case_id": "tri-demo",
            "output_contract": {"case_id": "编号", "cleaned_table": "清洗表",
                                "cross_table_report": "跨表报告", "reconciliation": "对账"},
        }, ensure_ascii=False))
        write_text(case / "dictionary.md", """# 数据字典
缺失码: -999, <LOD

## t1 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L
measured_date: 测量日期
note: 备注文本

## t2 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 μg/mL；QC 范围 0-100 μg/mL
measured_date: 测量日期
note: 备注文本

## t3 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 ng/mL；QC 范围 0-100000 ng/mL
measured_date: 测量日期
note: 备注文本
""")
        rows = {
            "t1": [("S1", "2.0", "2024-01-01", "ok"), ("S2", "3.0", "2024-01-02", "ok"),
                   ("S3", "<LOD", "2024-01-03", "ok"), ("S4", "5.0", "2024-01-04", "ok")],
            "t2": [("S1", "2.0", "2024-01-01", "ok"), ("S2", "3.0", "2024-01-02", "ok"),
                   ("S3", "4.0", "2024-01-03", "ok"), ("S4", "5.5", "2024-01-04", "ok")],
            "t3": [("S1", "2000", "2024-01-01", "ok"), ("S2", "3000", "2024-01-02", "ok"),
                   ("S3", "4000", "2024-01-03", "ok"), ("S4", "5000", "2024-01-04", "ok")],
        }
        for tn, rs in rows.items():
            lines = ["sample_id,conc,measured_date,note"] + [",".join(r) for r in rs]
            write_text(case / f"{tn}.csv", "\n".join(lines) + "\n")
        wk, out = self.tmp / "tri_wk", self.tmp / "tri_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        ct = read_json(out / "cross_table_report.json")
        self.assertEqual(ct["keys_total_unique"], 4)
        self.assertEqual(ct["keys_in_multiple_tables"], 4)
        self.assertEqual(ct["canonical_units"], {"conc": "mg/L"})
        self.assertEqual(ct["comparisons"]["conc"], {"match": 2, "mismatch": 1, "partial_missing": 1})
        self.assertEqual(ct["conflicts_total"], 1)
        confs = list(csv.DictReader((out / "cross_table_conflicts.csv").read_text(encoding="utf-8").splitlines()))
        self.assertEqual([(c["key"], c["field"]) for c in confs], [("s4", "conc")])
        merged = list(csv.DictReader((out / "merged_master.csv").read_text(encoding="utf-8").splitlines()))
        self.assertEqual(len(merged), 4)
        with open(out / "cleaned_t2.csv", newline="", encoding="utf-8") as f:
            t2 = {r["sample_id"]: r for r in csv.DictReader(f)}
        with open(out / "cleaned_t3.csv", newline="", encoding="utf-8") as f:
            t3 = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(t2["S1"]["conc__mg/L"], "2")      # 2 μg/mL = 2 mg/L
        self.assertEqual(t3["S1"]["conc__mg/L"], "2")      # 2000 ng/mL = 2 mg/L
        self.assertEqual(t3["S4"]["conc__mg/L"], "5")      # 5000 ng/mL = 5 mg/L
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["tables"]["t2"]["fields"]["conc"]["conversions"]["factor"], "1")
        self.assertEqual(m["tables"]["t3"]["fields"]["conc"]["conversions"]["factor"], "0.001")
        self.assertEqual(m["summary"]["missing_cells"], 1)
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])
        self.assertTrue(verify_evidence.verify(out)["all_ok"])

    def test_gbk_and_utf16_files(self):
        case = self.tmp / "encdir"
        case.mkdir()
        write_text(case / "dictionary.md", """# 数据字典
缺失码: -999, <LOD
## data_gbk 数据字典
sample_id: 样品编号
conc: 浓度；单位 mg/L；QC 范围 0-100 mg/L
note: 备注
## data_utf16 数据字典
sample_id: 样品编号
conc: 浓度；单位 mg/L；QC 范围 0-100 mg/L
note: 备注
""")
        gbk_text = "sample_id,conc,note\nS-01,2.5,正常\nS-02,<LOD,低于检出限\n"
        utf16_text = "sample_id,conc,note\nS-01,2.5,正常\nS-03,3.5,备注\n"
        (case / "data_gbk.csv").write_bytes(gbk_text.encode("gb18030"))
        (case / "data_utf16.csv").write_bytes(utf16_text.encode("utf-16"))
        wk, out = self.tmp / "encdir_wk", self.tmp / "encdir_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        with open(out / "cleaned_data_gbk.csv", newline="", encoding="utf-8") as f:
            g = {r["sample_id"]: r for r in csv.DictReader(f)}
        with open(out / "cleaned_data_utf16.csv", newline="", encoding="utf-8") as f:
            u = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(g["S-01"]["note"], "正常")
        self.assertEqual(g["S-02"]["note"], "低于检出限")
        self.assertEqual(g["S-02"]["conc__missing_type"], "低于检出限")
        self.assertEqual(u["S-03"]["note"], "备注")
        for p in (out / "cleaned_data_gbk.csv", out / "cleaned_data_utf16.csv"):
            self.assertNotIn("\ufffd", p.read_text(encoding="utf-8"))
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["summary"]["rows_in"], 4)
        self.assertEqual(m["summary"]["rows_out"], 4)
        self.assertEqual(m["summary"]["missing_cells"], 1)
        ct = read_json(out / "cross_table_report.json")
        self.assertEqual(ct["keys_total_unique"], 3)
        self.assertEqual(ct["keys_in_multiple_tables"], 1)
        self.assertEqual(ct["conflicts_total"], 0)
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])

    def test_workorder_output_aliases_and_columns(self):
        case = self.tmp / "wo"
        case.mkdir()
        write_text(case / "dictionary.md", """# 数据字典
缺失码: -999, <LOD
## raw 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L；换算为 mg/L
note: 备注
""")
        write_text(case / "raw.csv", "sample_id,conc,note\nS-01,2.5,ok\nS-02,<LOD,low\n")
        write_text(case / "task.md", "# Runtime contract\n提交 result.json、GITHUB_URL.txt 与 SUBMISSION.md；输入 raw.csv。\n")
        # case.json 带 UTF-8 BOM，验证 BOM 容错与契约文件名映射
        (case / "case.json").write_bytes(json.dumps({
            "case_id": "wo-demo",
            "output_contract": {
                "case_id": "案例编号",
                "cleaned_data": "清洗后的主表文件 cleaned_data.csv",
                "workorder_spec": "工单核对 workorder_spec.json",
                "reviewer_note": "无法映射字段",
            },
        }, ensure_ascii=False).encode("utf-8-sig"))
        write_text(case / "workorder.md", """# 清洗工单
## 输出要求
- 输出清洗后的主表：`cleaned_data.csv`
- 输出列：sample_id, conc_mgL, note
- 交付补充表：`cleaned_extra.csv`
- columns: sample_id, does_not_exist
- 质量报告：`quality_report.md`
- 输入文件 data.csv 不要求输出
""")
        wk, out = self.tmp / "wo_wk", self.tmp / "wo_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        ws = read_json(out / "workorder_spec.json")
        self.assertEqual(ws["requested"], ["cleaned_data.csv", "cleaned_extra.csv", "quality_report.md"])
        sat = {s["file"]: s for s in ws["satisfied"]}
        self.assertEqual(sat["cleaned_data.csv"]["action"], "alias_with_columns")
        self.assertEqual(sat["cleaned_data.csv"]["source"], "cleaned_raw.csv")
        self.assertEqual(sat["cleaned_extra.csv"]["action"], "alias_full_fallback")
        self.assertEqual(sat["cleaned_extra.csv"]["columns_unresolved"], ["does_not_exist"])
        self.assertEqual([a["file"] for a in ws["already_present"]], ["quality_report.md"])
        self.assertEqual([(u["file"], u["reason"]) for u in ws["unresolved"]],
                         [("cleaned_extra.csv", "columns_not_found")])
        # 指定列视图：请求列名写回表头，conc_mgL 规范化匹配到 conc__mg/L
        with open(out / "cleaned_data.csv", newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), ["sample_id", "conc_mgL", "note"])
        self.assertEqual(rows[0]["sample_id"], "S-01")
        self.assertEqual(rows[0]["conc_mgL"], "2.5")
        res = read_json(out / "result.json")
        self.assertEqual(res["case_id"], "wo-demo")
        self.assertEqual(res["cleaned_data"], "cleaned_data.csv")
        self.assertEqual(res["workorder_spec"], "workorder_spec.json")
        self.assertEqual(res["output_contract"]["unresolved"], ["reviewer_note"])
        self.assertEqual(res["workorder"]["requested"], ws["requested"])
        self.assertEqual(res["workorder"]["unresolved"], ["cleaned_extra.csv"])
        self.assertIn("cleaned_data.csv", res["artifacts"]["workorder"]["files"])
        # 工单列清单行不得污染字段推断：note 保持文本，parse_errors 为 0
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["summary"]["parse_errors"], 0)
        self.assertEqual(m["tables"]["raw"]["fields"]["conc"]["stats"]["n_valid"], 1)
        self.assertNotIn("stats", m["tables"]["raw"]["fields"]["note"])
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])
        self.assertTrue(verify_evidence.verify(out)["all_ok"])
        # 标准库回退同样执行工单输出
        out_s = self.tmp / "wo_out_S"
        cp = subprocess.run([sys.executable, "-S", str(ROOT / "scripts" / "minimal_run.py"),
                             "--auto", str(case), "--workdir", str(self.tmp / "wo_wk_S"),
                             "--out", str(out_s), "--strict"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stdout[-1500:] + cp.stderr[-1500:])
        self.assertEqual(read_json(out_s / "workorder_spec.json")["requested"], ws["requested"])
        with open(out_s / "cleaned_data.csv", newline="", encoding="utf-8") as f:
            rows_s = list(csv.DictReader(f))
        self.assertEqual(list(rows_s[0].keys()), ["sample_id", "conc_mgL", "note"])

    def test_multi_sheet_xlsx_auto(self):
        try:
            from openpyxl import Workbook
        except Exception:
            self.skipTest("openpyxl not installed")
        case = self.tmp / "xlsxcase"
        case.mkdir()
        write_text(case / "dictionary.md", """# 数据字典
缺失码: -999, <LOD
## t1 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L
note: 备注
## t2 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 μg/mL；QC 范围 0-100 μg/mL
note: 备注
""")
        wb = Workbook()
        ws1 = wb.active
        ws1.title = "t1"
        ws1.append(["sample_id", "conc", "note"])
        ws1.append(["S1", "2.0", "ok"])
        ws1.append(["S2", "3.0", "ok"])
        ws2 = wb.create_sheet("t2")
        ws2.append(["sample_id", "conc", "note"])
        ws2.append(["S1", "2.0", "ok"])
        ws2.append(["S2", "3.5", "ok"])
        ws2.append(["S3", "4.0", "ok"])
        wb.save(case / "workbook.xlsx")
        wk, out = self.tmp / "xlsx_wk", self.tmp / "xlsx_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        cfg = read_json(wk / "auto_config.json")
        self.assertEqual(sorted(i["name"] for i in cfg["inputs"]), ["t1", "t2"])
        self.assertEqual(sorted(i["sheet"] for i in cfg["inputs"]), ["t1", "t2"])
        self.assertTrue((out / "cleaned_t1.csv").exists())
        self.assertTrue((out / "cleaned_t2.csv").exists())
        m = read_json(out / "report_metrics.json")
        self.assertEqual(sorted(m["tables"].keys()), ["t1", "t2"])
        self.assertEqual(m["tables"]["t1"]["rows_out"], 2)
        self.assertEqual(m["tables"]["t2"]["rows_out"], 3)
        self.assertEqual(m["tables"]["t2"]["fields"]["conc"]["stats"]["unit"], "μg/mL")
        ct = read_json(out / "cross_table_report.json")
        self.assertEqual(ct["keys_total_unique"], 3)
        self.assertEqual(ct["keys_in_multiple_tables"], 2)
        self.assertEqual(ct["canonical_units"], {"conc": "mg/L"})
        self.assertEqual(ct["comparisons"]["conc"], {"match": 1, "mismatch": 1, "partial_missing": 0})
        with open(out / "cleaned_t2.csv", newline="", encoding="utf-8") as f:
            t2 = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(t2["S2"]["conc__mg/L"], "3.5")
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])
        self.assertTrue(verify_evidence.verify(out)["all_ok"])

    def test_v32_workorder_formats_aliases_and_custom_missing(self):
        case = self.tmp / "wo32"
        case.mkdir()
        write_text(case / "dictionary.md", """# 数据字典
缺失码: -99、缺测、—, <LOD
## raw 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L；换算为 mg/L
note: 备注
""")
        write_text(case / "raw.csv",
                   "sample_id,conc,note\nS-01,2.5,ok\nS-02,-99,m1\nS-03,缺测,m2\nS-04,—,m3\nS-05,<LOD,low\n")
        write_text(case / "workorder.md", """# 清洗工单
## 输出要求
- 输出清洗后的主表：`results/cleaned_data.tsv`
- 输出列：sample_id, 浓度(mg/L), note
- 另存 Excel：`cleaned_data.xlsx`
- 另存中文标签列：`cleaned_zh.csv`
- columns: 样品编号, 质量浓度, 备注
- 质量报告：`quality_report.md`
- 另存项目符号列清单：`cleaned_bullets.csv`

## 输出列
- sample_id
- 质量浓度
""")
        (case / "case.json").write_bytes(json.dumps({
            "case_id": "wo32-demo",
            "output_contract": {
                "cleaned_data": "清洗主表 results/cleaned_data.tsv",
                "note": "无法映射字段",
            },
        }, ensure_ascii=False).encode("utf-8-sig"))
        wk, out = self.tmp / "wo32_wk", self.tmp / "wo32_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        cfg = read_json(wk / "auto_config.json")
        for tok in ("-99", "缺测", "—"):
            self.assertIn(tok, cfg["missing_codes"])
        ws = read_json(out / "workorder_spec.json")
        self.assertEqual(ws["requested"], ["results/cleaned_data.tsv", "cleaned_data.xlsx",
                                           "cleaned_zh.csv", "quality_report.md", "cleaned_bullets.csv"])
        sat = {s["file"]: s for s in ws["satisfied"]}
        self.assertEqual(sat["results/cleaned_data.tsv"]["action"], "alias_with_columns")
        self.assertEqual(sat["cleaned_data.xlsx"]["action"], "alias_full")
        self.assertEqual(sat["cleaned_zh.csv"]["action"], "alias_with_columns")
        self.assertEqual(sat["cleaned_bullets.csv"]["action"], "alias_with_columns")
        self.assertEqual(sat["cleaned_bullets.csv"]["columns_written"], ["sample_id", "质量浓度"])
        # 嵌套路径 + 真正 TSV（制表符）+ 中文标签列别名
        with open(out / "results" / "cleaned_data.tsv", newline="", encoding="utf-8") as f:
            rd = csv.reader(f, delimiter="\t")
            header_tsv = next(rd)
            rows_tsv = list(rd)
        self.assertEqual(header_tsv, ["sample_id", "浓度(mg/L)", "note"])
        self.assertEqual(len(rows_tsv), 5)
        self.assertEqual(rows_tsv[0][1], "2.5")
        self.assertEqual(rows_tsv[1][1], "")
        self.assertEqual(rows_tsv[2][1], "")
        self.assertEqual(rows_tsv[3][1], "")
        with open(out / "cleaned_zh.csv", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, ["样品编号", "质量浓度", "备注"])
            zh_rows = list(reader)
        self.assertEqual(zh_rows[0]["样品编号"], "S-01")
        self.assertEqual(zh_rows[0]["质量浓度"], "2.5")
        with open(out / "cleaned_bullets.csv", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, ["sample_id", "质量浓度"])
            bullets = list(reader)
        self.assertEqual(bullets[0]["sample_id"], "S-01")
        self.assertEqual(bullets[0]["质量浓度"], "2.5")
        # .xlsx 别名导出
        from openpyxl import load_workbook
        wb = load_workbook(out / "cleaned_data.xlsx", read_only=True)
        vals = list(wb.active.iter_rows(values_only=True))
        wb.close()
        self.assertEqual(len(vals), 6)
        self.assertIn("sample_id", vals[0])
        self.assertIn("conc__mg/L", vals[0])
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["summary"]["parse_errors"], 0)
        self.assertEqual(m["tables"]["raw"]["fields"]["conc"]["stats"]["n_valid"], 1)
        res = read_json(out / "result.json")
        self.assertEqual(res["case_id"], "wo32-demo")
        self.assertEqual(res["cleaned_data"], "results/cleaned_data.tsv")
        self.assertEqual(res["output_contract"]["unresolved"], ["note"])
        self.assertTrue(verify_evidence.verify(out)["all_ok"])
        # 标准库回退：TSV/嵌套路径/中文别名可用；xlsx 无 pandas 时显式 unresolved
        out_s = self.tmp / "wo32_out_S"
        cp = subprocess.run([sys.executable, "-S", str(ROOT / "scripts" / "minimal_run.py"),
                             "--auto", str(case), "--workdir", str(self.tmp / "wo32_wk_S"),
                             "--out", str(out_s), "--strict"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stdout[-1500:] + cp.stderr[-1500:])
        self.assertTrue((out_s / "results" / "cleaned_data.tsv").exists())
        ws_s = read_json(out_s / "workorder_spec.json")
        uns = {u["file"]: u["reason"] for u in ws_s["unresolved"]}
        self.assertEqual(uns.get("cleaned_data.xlsx"), "xlsx_export_unavailable")

    def test_v32_workorder_rules_and_cross_table_priority(self):
        case = self.tmp / "rules32"
        case.mkdir()
        write_text(case / "dictionary.md", """# 数据字典
缺失码: -99
## table_a 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L
## table_b 数据字典
sample_id: 样品编号
conc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L
""")
        write_text(case / "table_a.csv", "sample_id,conc\nA1,10\nA1,12\nA2,999\n")
        write_text(case / "table_b.csv", "sample_id,conc\nA1,11\nA2,10\n")
        write_text(case / "workorder.md", """# 清洗工单
## 规则
- 异常值删除（conc），判定依据 QC 范围。
- 重复记录保留最后一条。
- 跨表冲突以 table_a 为准。
""")
        wk, out = self.tmp / "rules32_wk", self.tmp / "rules32_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        cfg = read_json(wk / "auto_config.json")
        self.assertEqual(cfg["fields"]["conc"]["outliers"]["decision"], "drop")
        self.assertTrue(cfg["fields"]["conc"]["outliers"].get("basis_authorization"))
        self.assertEqual(cfg["dedupe"]["keep"], "last")
        self.assertEqual(cfg["cross_table"]["priority_tables"], ["table_a", "table_b"])
        with open(out / "outliers.csv", newline="", encoding="utf-8") as f:
            outl = list(csv.DictReader(f))
        self.assertTrue(any(r["decision"] == "drop" and r["raw_value"] == "999" for r in outl))
        with open(out / "cleaned_table_a.csv", newline="", encoding="utf-8") as f:
            ta = {r["sample_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(ta["A1"]["conc__clean"], "12")
        self.assertNotIn("A2", ta)
        ct = read_json(out / "cross_table_report.json")
        self.assertEqual(ct["conflicts_total"], 1)
        self.assertEqual(ct["priority_resolutions"], 1)
        self.assertEqual(ct["priority_tables"], ["table_a", "table_b"])
        with open(out / "merged_master.csv", newline="", encoding="utf-8") as f:
            merged = {(r["key"] or "").lower(): r for r in csv.DictReader(f)}
        self.assertEqual(merged["a1"]["conc__canonical"], "12")
        self.assertEqual(merged["a1"]["conc__resolved_by"], "table_a")
        with open(out / "cross_table_conflicts.csv", newline="", encoding="utf-8") as f:
            conf = list(csv.DictReader(f))
        self.assertEqual(len(conf), 1)
        self.assertEqual(conf[0]["needs_review"], "no")
        self.assertEqual(conf[0]["priority_table"], "table_a")
        # 标准库回退同样执行工单规则与跨表优先级
        out_s = self.tmp / "rules32_out_S"
        cp = subprocess.run([sys.executable, "-S", str(ROOT / "scripts" / "minimal_run.py"),
                             "--auto", str(case), "--workdir", str(self.tmp / "rules32_wk_S"),
                             "--out", str(out_s), "--strict"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(cp.returncode, 0, cp.stdout[-1500:] + cp.stderr[-1500:])
        ct_s = read_json(out_s / "cross_table_report.json")
        self.assertEqual(ct_s["conflicts_total"], 1)
        self.assertEqual(ct_s["priority_resolutions"], 1)
        self.assertEqual(ct_s["priority_tables"], ["table_a", "table_b"])
        with open(out_s / "merged_master.csv", newline="", encoding="utf-8") as f:
            merged_s = {(r["key"] or "").lower(): r for r in csv.DictReader(f)}
        self.assertEqual(merged_s["a1"]["conc__canonical"], "12")
        self.assertEqual(merged_s["a1"]["conc__resolved_by"], "table_a")

    def test_embedded_dictionary_and_required_outputs_id_fallback(self):
        case = self.tmp / "emb"
        case.mkdir()
        write_text(case / "case.json", json.dumps({
            "id": "case-x",
            "dictionary": "sample_id: 样品编号\nconc: 质量浓度；单位 mg/L；QC 范围 0-100 mg/L\nnote: 备注",
            "required_outputs": ["case_id", "cleaned_table", "summary", "quality_report", "review_me"],
        }, ensure_ascii=False))
        write_text(case / "data.csv", "sample_id,conc,note\nA1,10,ok\nA2,20,ok\n")
        wk, out = self.tmp / "emb_wk", self.tmp / "emb_out"
        code = rc.main(["--auto", str(case), "--workdir", str(wk), "--out", str(out), "--strict"])
        self.assertEqual(code, 0)
        res = read_json(out / "result.json")
        self.assertEqual(res["case_id"], "case-x")          # id 回退
        oc = res["output_contract"]
        self.assertEqual(oc["required"], ["case_id", "cleaned_table", "summary", "quality_report", "review_me"])
        self.assertIn("review_me", oc["unresolved"])
        self.assertIn("cleaned_table", oc["auto_filled"])
        self.assertEqual(oc["source"], "case.json")         # 不泄漏绝对路径
        self.assertFalse(Path(oc["source"]).is_absolute())
        rules_text = (out / "rules.csv").read_text(encoding="utf-8")
        self.assertIn("qc_max=100", rules_text)             # 内嵌字典行被解析
        m = read_json(out / "report_metrics.json")
        self.assertEqual(m["tables"]["data"]["fields"]["conc"]["stats"]["unit"], "mg/L")
        self.assertTrue(read_json(out / "report_reconciliation.json")["all_match"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
