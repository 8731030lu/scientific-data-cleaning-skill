# -*- coding: utf-8 -*-
"""tests/test_v3.py — v3 能力回归：乱码修复、单位别名、--auto、跨表对齐、output_contract、标准库回退。"""
import csv
import json
import shutil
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
