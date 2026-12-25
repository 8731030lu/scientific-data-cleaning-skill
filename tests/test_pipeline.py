# -*- coding: utf-8 -*-
"""tests/test_pipeline.py — run_cleaning.py (Skill v2.0) 回归测试。

运行:  python -m unittest discover -s tests -v
覆盖: 缺失分型/LOD、数值解析与单位可逆换算、近似重复与冲突、异常值三类决策、
      日期 ISO 化与歧义、配置校验、空表/全列缺失、文件损坏/缺失、未知单位、
      SQLite 只读、分隔符探测、确定性重跑、对账防篡改、LOD 替代、金标准回归。
全部数据为合成测试数据，非任何正式案例。
"""
import csv
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_cleaning as rc  # noqa: E402

GOLD = Path(__file__).resolve().parent / "gold"


def write_csv(path, header, rows, sep=","):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=sep)
        w.writerow(header)
        w.writerows(rows)


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_lf(path):
    """跨平台黄金哈希：先把 CRLF 归一为 LF（Windows/Linux 输出逐字节比较）。"""
    data = Path(path).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sdc_test_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def run_simple(self, rows, fields, header=("id", "val"), extra=None, name="case", strict=True):
        d = self.tmp / name
        d.mkdir(parents=True, exist_ok=True)
        write_csv(d / "data.csv", list(header), rows)
        cfg = {
            "case_id": name,
            "inputs": [{"path": "data.csv", "kind": "csv", "name": "data",
                        "encoding": "auto", "sep": "auto"}],
            "missing_codes": ["", "-999", "NA", "N/A", "<LOD", "ＮＡ"],
            "fields": fields,
        }
        if extra:
            cfg.update(extra)
        cfg["_base_dir"] = str(d)
        code = rc.run(cfg, d / "work", strict=strict)
        return code, d / "work" / "out"

    @staticmethod
    def idf():
        return {"kind": "id", "id_field": True, "basis": "test id"}

    @staticmethod
    def numf(**kw):
        f = {"kind": "number", "unit": "mg/L", "qc_min": 0, "qc_max": 1000,
             "basis": "test number", "outliers": {"methods": ["bounds"], "decision": "flag"}}
        f.update(kw)
        return f


class TestMissing(Base):
    def test_missing_types_zero_and_lod(self):
        rows = [("A", "5"), ("B", "-999"), ("C", "0"), ("D", "<LOD"),
                ("E", "<0.05"), ("F", "ＮＡ")]
        code, out = self.run_simple(rows, {"id": self.idf(), "val": self.numf()})
        self.assertEqual(code, 0)
        cleaned = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(cleaned["B"]["val__missing_type"], "录入缺失")
        self.assertEqual(cleaned["C"]["val__missing_type"], "")
        self.assertEqual(cleaned["C"]["val__num"], "0")  # 真值 0 保留
        self.assertEqual(cleaned["D"]["val__missing_type"], "低于检出限")
        self.assertEqual(cleaned["E"]["val__missing_type"], "低于检出限")
        self.assertEqual(cleaned["F"]["val__missing_type"], "录入缺失")
        # 不填补：缺失行没有数值
        for k in ("B", "D", "E", "F"):
            self.assertEqual(cleaned[k]["val__num"], "")
        metrics = read_json(out / "report_metrics.json")
        miss = metrics["tables"]["data"]["fields"]["val"]["missing"]
        self.assertEqual(miss["count"], 4)
        self.assertEqual(miss["by_type"], {"低于检出限": 2, "录入缺失": 2})
        self.assertEqual(miss["lod_values"], ["0.05"])
        self.assertEqual(miss["rate_pct"], "66.67")

    def test_lod_substitution_requires_authorization(self):
        rows = [("A", "<0.5"), ("B", "2")]
        # 无授权：保持删失，不替代
        code, out = self.run_simple(rows, {"id": self.idf(), "val": self.numf()}, name="noauth")
        cleaned = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(cleaned["A"]["val__num"], "")
        # 有工单授权：LOD/2 替代并记 change_log
        fields = {"id": self.idf(),
                  "val": self.numf(lod_policy={"mode": "half_lod", "authorized_by": "工单 §3 授权"})}
        code, out = self.run_simple(rows, fields, name="auth")
        cleaned = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(cleaned["A"]["val__num"], "0.25")
        self.assertEqual(cleaned["A"]["val__missing_type"], "低于检出限")
        ch = read_rows(out / "change_log.csv")
        self.assertTrue(any(c["action"] == "lod_substitute" and c["new_value"] == "0.25" for c in ch))
        metrics = read_json(out / "report_metrics.json")
        self.assertEqual(metrics["tables"]["data"]["fields"]["val"].get("lod_substitutions"), 1)


class TestNumeric(Base):
    def test_parse_thousands_scientific_and_unit_roundtrip(self):
        rows = [("A", "1.2e3"), ("B", "1,234.5"), ("C", "abc"), ("D", "2.5")]
        fields = {"id": self.idf(),
                  "val": self.numf(thousands=",", qc_max=100000,
                                   convert_to={"unit": "g/L", "factor": "0.001"})}
        code, out = self.run_simple(rows, fields)
        self.assertEqual(code, 0)
        cleaned = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(cleaned["A"]["val__num"], "1200")
        self.assertEqual(cleaned["A"]["val__g/L"], "1.2")
        self.assertEqual(cleaned["B"]["val__num"], "1234.5")
        self.assertEqual(cleaned["B"]["val__g/L"], "1.2345")
        self.assertEqual(cleaned["D"]["val__num"], "2.5")
        self.assertEqual(cleaned["D"]["val__g/L"], "0.0025")
        self.assertTrue(cleaned["C"]["val__parse_flag"].startswith("parse_error"))
        self.assertEqual(cleaned["C"]["val__num"], "")
        # 原值列保留（可逆）
        self.assertEqual(cleaned["A"]["val"], "1.2e3")
        metrics = read_json(out / "report_metrics.json")
        fm = metrics["tables"]["data"]["fields"]["val"]
        self.assertEqual(fm["conversions"]["n"], 3)
        self.assertTrue(fm["conversions"]["roundtrip_ok"])
        self.assertEqual(fm["parse_errors"], 1)

    def test_unknown_unit_skips_conversion(self):
        rows = [("A", "5")]
        fields = {"id": self.idf(),
                  "val": self.numf(unit="unknown", convert_to={"unit": "g/L", "factor": "1000"})}
        code, out = self.run_simple(rows, fields)
        self.assertEqual(code, 0)
        metrics = read_json(out / "report_metrics.json")
        conv = metrics["tables"]["data"]["fields"]["val"]["conversions"]
        self.assertEqual(conv.get("skipped"), "unit_uncertain")
        self.assertEqual(conv["n"], 0)
        res = read_json(out / "result.json")
        self.assertTrue(any(u.get("issue") == "unit_uncertain" for u in res["uncertainty"]))


class TestDedupe(Base):
    def test_near_key_grouping_and_conflicts(self):
        rows = [("S-01", "12.5", "a"), ("s 01", "12.500", "b"),
                ("S01", "12.5", "a"), ("S-02", "7", "c")]
        fields = {"id": self.idf(), "val": self.numf(), "note": {"kind": "text", "basis": "t"}}
        extra = {"dedupe": {"keys": ["id"], "key_norm": ["strip", "casefold", "fullwidth"],
                            "remove_chars": [" ", "-", "_"], "keep": "first",
                            "basis": "test dedupe"}}
        code, out = self.run_simple(rows, fields, header=("id", "val", "note"), extra=extra)
        self.assertEqual(code, 0)
        cleaned = read_rows(out / "cleaned_data.csv")
        self.assertEqual(len(cleaned), 2)
        self.assertEqual({r["id"] for r in cleaned}, {"S-01", "S-02"})
        dropped = read_rows(out / "dropped.csv")
        self.assertEqual(len(dropped), 2)
        self.assertTrue(all(d["reason"] == "duplicate" for d in dropped))
        conflicts = read_rows(out / "conflicts.csv")
        # 12.5 与 12.500 数值等价不算冲突；note a/b 冲突记 1 条
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["field"], "note")
        self.assertEqual(conflicts[0]["needs_review"], "yes")
        metrics = read_json(out / "report_metrics.json")
        self.assertEqual(metrics["tables"]["data"]["duplicates"]["groups"], 1)
        self.assertEqual(metrics["tables"]["data"]["duplicates"]["conflicts"], 1)


class TestOutliers(Base):
    ROWS = [("A", "10"), ("B", "11"), ("C", "12"), ("D", "13"), ("E", "14"), ("F", "100")]

    def _fields(self, decision="flag", auth=None, methods=("bounds", "iqr", "mad")):
        o = {"methods": list(methods), "iqr_k": "1.5", "mad_threshold": "3.5",
             "decision": decision, "basis": "test outlier"}
        if auth:
            o["basis_authorization"] = auth
        return {"id": self.idf(), "val": self.numf(outliers=o)}

    def test_default_flag_keeps_value(self):
        code, out = self.run_simple(self.ROWS, self._fields())
        self.assertEqual(code, 0)
        rows = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows["F"]["val"], "100")
        self.assertEqual(rows["F"]["val__num"], "100")
        self.assertIn("outlier(", rows["F"]["flag_val"])
        self.assertIn("iqr", rows["F"]["flag_val"])
        self.assertIn("mad", rows["F"]["flag_val"])
        outs = read_rows(out / "outliers.csv")
        self.assertEqual(len(outs), 1)
        self.assertEqual(outs[0]["decision"], "flag")

    def test_authorized_drop(self):
        code, out = self.run_simple(self.ROWS, self._fields("drop", "工单 §5 授权剔除"), name="dropcase")
        self.assertEqual(code, 0)
        self.assertEqual(len(read_rows(out / "cleaned_data.csv")), 5)
        dropped = read_rows(out / "dropped.csv")
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["reason"], "outlier:val")
        outs = read_rows(out / "outliers.csv")
        self.assertEqual(outs[0]["decision"], "drop")

    def test_authorized_winsorize(self):
        code, out = self.run_simple(self.ROWS, self._fields("winsorize", "工单 §5 授权盖帽"), name="wins")
        self.assertEqual(code, 0)
        rows = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows["F"]["val__num"], "100")        # 解析值保留
        self.assertEqual(rows["F"]["val"], "100")             # 原值保留
        self.assertEqual(rows["F"]["val__winsorized"], "17.5")  # IQR 上界
        self.assertEqual(rows["F"]["val__clean"], "17.5")
        ch = read_rows(out / "change_log.csv")
        self.assertTrue(any(c["action"] == "winsorize" and c["new_value"] == "17.5" for c in ch))
        # 统计基于盖帽后的清理值：max=17.5
        metrics = read_json(out / "report_metrics.json")
        self.assertEqual(metrics["tables"]["data"]["fields"]["val"]["stats"]["max"], "17.5")

    def test_drop_without_authorization_downgraded(self):
        code, out = self.run_simple(self.ROWS, self._fields("drop"), name="noauth")
        self.assertEqual(code, 0)
        self.assertEqual(len(read_rows(out / "cleaned_data.csv")), 6)
        outs = read_rows(out / "outliers.csv")
        self.assertEqual(outs[0]["decision"], "flag")
        res = read_json(out / "result.json")
        self.assertTrue(any(u.get("issue") == "outlier_decision_downgraded" for u in res["uncertainty"]))


class TestDates(Base):
    def test_iso_and_ambiguous(self):
        rows = [("A", "2023/1/6"), ("B", "2023-01-07"),
                ("C", "01/02/2003"), ("D", "not-a-date")]
        fields = {"id": self.idf(),
                  "dt": {"kind": "date", "basis": "test date",
                         "date_formats": ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y"]}}
        code, out = self.run_simple(rows, fields, header=("id", "dt"))
        self.assertEqual(code, 0)
        rows_out = {r["id"]: r for r in read_rows(out / "cleaned_data.csv")}
        self.assertEqual(rows_out["A"]["dt__iso"], "2023-01-06T00:00:00")
        self.assertEqual(rows_out["A"]["dt__date_flag"], "")
        self.assertEqual(rows_out["B"]["dt__iso"], "2023-01-07T00:00:00")
        self.assertTrue(rows_out["C"]["dt__date_flag"].startswith("date_ambiguous"))
        self.assertEqual(rows_out["C"]["dt__iso"], "")
        self.assertEqual(rows_out["D"]["dt__date_flag"], "date_unparsed")
        # 原值列保留
        self.assertEqual(rows_out["A"]["dt"], "2023/1/6")
        metrics = read_json(out / "report_metrics.json")
        dm = metrics["tables"]["data"]["fields"]["dt"]["date"]
        self.assertEqual(dm, {"parsed": 2, "ambiguous": 1, "unparsed": 1})


class TestConfigValidation(Base):
    def test_validation_errors(self):
        errors, _ = rc.validate_config({})
        self.assertTrue(len(errors) >= 3)
        cfg = {"case_id": "x", "inputs": [{"path": "a.csv", "kind": "csv"}],
               "fields": {"v": {"kind": "number", "convert_to": {"unit": "g", "factor": "abc"}}}}
        errors, _ = rc.validate_config(cfg)
        self.assertTrue(any("factor" in e for e in errors))
        cfg2 = {"case_id": "x", "inputs": [{"path": "a.db", "kind": "sqlite"}],
                "fields": {"v": {"kind": "text"}}}
        errors, _ = rc.validate_config(cfg2)
        self.assertTrue(any("query" in e for e in errors))
        cfg3 = {"case_id": "x", "inputs": [{"path": "a.csv", "kind": "csv"}],
                "fields": {"v": {"kind": "number", "unit": "mg/L", "bogus_key": 1}}}
        errors, warnings = rc.validate_config(cfg3)
        self.assertEqual(errors, [])
        self.assertTrue(any("bogus_key" in w for w in warnings))

    def test_bad_config_returns_3(self):
        code = rc.run({}, self.tmp / "w", strict=False)
        self.assertEqual(code, 3)


class TestEdgeCases(Base):
    def test_empty_table(self):
        d = self.tmp / "empty"
        d.mkdir(parents=True, exist_ok=True)
        write_csv(d / "data.csv", ["id", "val"], [])
        cfg = {"case_id": "empty", "_base_dir": str(d),
               "inputs": [{"path": "data.csv", "kind": "csv", "name": "data"}],
               "fields": {"id": self.idf(), "val": self.numf()}}
        code = rc.run(cfg, d / "work")
        self.assertEqual(code, 0)
        m = read_json(d / "work" / "out" / "report_metrics.json")
        self.assertEqual(m["tables"]["data"]["rows_out"], 0)
        self.assertEqual(m["tables"]["data"]["fields"]["val"]["missing"]["rate_pct"], "0.00")

    def test_all_missing_column(self):
        rows = [("A", "-999"), ("B", "-999"), ("C", "-999")]
        code, out = self.run_simple(rows, {"id": self.idf(), "val": self.numf()})
        self.assertEqual(code, 0)
        m = read_json(out / "report_metrics.json")
        miss = m["tables"]["data"]["fields"]["val"]["missing"]
        self.assertEqual(miss["count"], 3)
        self.assertEqual(miss["rate_pct"], "100.00")
        self.assertEqual(m["tables"]["data"]["fields"]["val"]["stats"]["n_valid"], 0)

    def test_missing_and_corrupted_inputs_are_recorded(self):
        d = self.tmp / "badinputs"
        d.mkdir(parents=True, exist_ok=True)
        write_csv(d / "good.csv", ["id", "val"], [("A", "5")])
        (d / "empty_file.csv").write_bytes(b"")
        cfg = {"case_id": "bad", "_base_dir": str(d),
               "inputs": [{"path": "nope.csv", "kind": "csv", "name": "missing_file"},
                          {"path": "empty_file.csv", "kind": "csv", "name": "corrupt"},
                          {"path": "good.csv", "kind": "csv", "name": "good"}],
               "fields": {"id": self.idf(), "val": self.numf()},
               "missing_codes": ["", "-999"]}
        code = rc.run(cfg, d / "work")
        self.assertEqual(code, 0)
        res = read_json(d / "work" / "out" / "result.json")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["failures"]), 2)
        names = {f["input"] for f in res["failures"]}
        self.assertEqual(names, {"missing_file", "corrupt"})
        self.assertEqual(len(read_rows(d / "work" / "out" / "cleaned_good.csv")), 1)


class TestSqlite(Base):
    def test_readonly_sqlite_query_and_bad_query(self):
        d = self.tmp / "sql"
        d.mkdir(parents=True, exist_ok=True)
        db = d / "data.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE m (id TEXT, val TEXT)")
        con.executemany("INSERT INTO m VALUES (?,?)", [("A", "5"), ("B", "-999")])
        con.commit()
        con.close()
        h_before = sha256(db)
        cfg = {"case_id": "sql", "_base_dir": str(d),
               "inputs": [{"path": "data.db", "kind": "sqlite", "name": "db",
                           "query": "SELECT id, val FROM m"}],
               "fields": {"id": self.idf(), "val": self.numf()},
               "missing_codes": ["", "-999"]}
        code = rc.run(cfg, d / "work")
        self.assertEqual(code, 0)
        self.assertEqual(sha256(db), h_before)  # 只读：原库未被改写
        rows = read_rows(d / "work" / "out" / "cleaned_db.csv")
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["id"]: r["val__missing_type"] for r in rows}["B"], "录入缺失")
        # 坏查询：记录错误原文，不补造数据
        d2 = self.tmp / "sqlbad"
        d2.mkdir(parents=True, exist_ok=True)
        shutil.copy(db, d2 / "data.db")
        cfg2 = {"case_id": "sqlbad", "_base_dir": str(d2),
                "inputs": [{"path": "data.db", "kind": "sqlite", "name": "db",
                            "query": "SELECT * FROM no_such_table"}],
                "fields": {"id": self.idf(), "val": self.numf()}}
        code2 = rc.run(cfg2, d2 / "work")
        self.assertEqual(code2, 2)
        res = read_json(d2 / "work" / "out" / "result.json")
        self.assertEqual(res["status"], "partial")
        self.assertIn("no_such_table", res["failures"][0]["error"])


class TestDelimiterAndDeterminism(Base):
    def test_semicolon_delimiter_sniff(self):
        d = self.tmp / "semi"
        d.mkdir(parents=True, exist_ok=True)
        write_csv(d / "data.csv", ["id", "val"], [("A", "5"), ("B", "7")], sep=";")
        cfg = {"case_id": "semi", "_base_dir": str(d),
               "inputs": [{"path": "data.csv", "kind": "csv", "name": "data", "sep": "auto"}],
               "fields": {"id": self.idf(), "val": self.numf()},
               "missing_codes": ["", "-999"]}
        code = rc.run(cfg, d / "work")
        self.assertEqual(code, 0)
        rows = read_rows(d / "work" / "out" / "cleaned_data.csv")
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["val__num"] for r in rows], ["5", "7"])

    def test_deterministic_rerun(self):
        cfg_path = ROOT / "examples" / "config_example.py"
        w1, w2 = self.tmp / "run1", self.tmp / "run2"
        c1 = rc.main([str(cfg_path), "--workdir", str(w1), "--strict"])
        c2 = rc.main([str(cfg_path), "--workdir", str(w2), "--strict"])
        self.assertEqual(c1, 0)
        self.assertEqual(c2, 0)
        m1 = read_json(w1 / "out" / "run_manifest.json")
        m2 = read_json(w2 / "out" / "run_manifest.json")
        h1 = m1["deterministic_artifacts_sha256"]
        h2 = m2["deterministic_artifacts_sha256"]
        self.assertEqual(h1, h2)  # 数据产物逐字节一致（含 PNG 与报告）
        self.assertTrue(any(k.startswith("cleaned_") for k in h1))
        self.assertIn("quality_report.md", h1)
        self.assertIn("charts/conc_by_sample.png", h1)


class TestReconciliation(Base):
    def test_tampered_report_is_detected(self):
        rows = [("A", "5"), ("B", "7")]
        code, out = self.run_simple(rows, {"id": self.idf(), "val": self.numf()})
        self.assertEqual(code, 0)
        metrics = read_json(out / "report_metrics.json")
        self.assertTrue(rc.reconcile_outputs(out, metrics)["all_match"])
        rp = out / "quality_report.md"
        txt = rp.read_text(encoding="utf-8")
        self.assertIn('"rows_out": 2', txt)
        rp.write_text(txt.replace('"rows_out": 2', '"rows_out": 999', 1), encoding="utf-8")
        rec = rc.reconcile_outputs(out, metrics)
        self.assertFalse(rec["all_match"])
        self.assertTrue(any("embedded_equals_metrics_file" in m["metric"] for m in rec["mismatches"]))

    def test_tampered_clean_table_is_detected(self):
        rows = [("A", "5"), ("B", "7")]
        code, out = self.run_simple(rows, {"id": self.idf(), "val": self.numf()})
        metrics = read_json(out / "report_metrics.json")
        cp = out / "cleaned_data.csv"
        rws = read_rows(cp)
        write_csv(cp, list(rws[0].keys()), [rws[0]])  # 删掉一行
        rec = rc.reconcile_outputs(out, metrics)
        self.assertFalse(rec["all_match"])
        mism = {m["metric"] for m in rec["mismatches"]}
        self.assertIn("tables.data.rows_out", mism)

    def test_strict_mode_returns_nonzero_on_mismatch(self):
        rows = [("A", "5"), ("B", "7")]
        code, out = self.run_simple(rows, {"id": self.idf(), "val": self.numf()})
        self.assertEqual(code, 0)
        metrics = read_json(out / "report_metrics.json")
        # 直接篡改 report_metrics.json 中的 rows_out
        metrics["tables"]["data"]["rows_out"] = 999
        (out / "report_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False), encoding="utf-8")
        rec = rc.reconcile_outputs(out, metrics)
        self.assertFalse(rec["all_match"])

    def test_strict_mode_exit_code_4(self):
        d = self.tmp / "strict4"
        d.mkdir(parents=True, exist_ok=True)
        write_csv(d / "data.csv", ["id", "val"], [("A", "5")])
        cfg = {"case_id": "strict4", "_base_dir": str(d),
               "inputs": [{"path": "data.csv", "kind": "csv", "name": "data"}],
               "fields": {"id": self.idf(), "val": self.numf()},
               "missing_codes": ["", "-999"]}
        orig = rc.reconcile_outputs
        rc.reconcile_outputs = lambda out, m: {
            "skill_version": rc.SKILL_VERSION, "all_match": False, "n_checks": 1,
            "n_mismatch": 1, "mismatches": [{"metric": "tampered"}], "checks": []}
        try:
            code = rc.run(cfg, d / "work", strict=True)
        finally:
            rc.reconcile_outputs = orig
        self.assertEqual(code, 4)


class TestGoldRegression(Base):
    def test_example_matches_gold(self):
        w = self.tmp / "gold_run"
        cfg_path = ROOT / "examples" / "config_example.py"
        code = rc.main([str(cfg_path), "--workdir", str(w), "--strict"])
        self.assertEqual(code, 0)
        got = read_json(w / "out" / "report_metrics.json")
        exp = read_json(GOLD / "expected_metrics.json")
        self.assertEqual(got, exp)
        exp_h = read_json(GOLD / "expected_hashes.json")
        for rel, h in exp_h.items():
            self.assertEqual(sha256_lf(w / "out" / rel), h, f"hash mismatch: {rel}")
        # 证据清单可复验
        ev = read_json(w / "out" / "evidence_manifest.json")
        for a in ev["artifacts"]:
            self.assertEqual(sha256(w / "out" / a["path"]), a["sha256"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
