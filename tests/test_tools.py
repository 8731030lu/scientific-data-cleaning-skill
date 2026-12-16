# -*- coding: utf-8 -*-
"""tests/test_tools.py — 工具脚本回归（suggest_config / verify_evidence）。"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_cleaning as rc  # noqa: E402
import suggest_config  # noqa: E402
import verify_evidence  # noqa: E402


class TestSuggestConfig(unittest.TestCase):
    def test_suggest_from_dictionary(self):
        cfg, warnings = suggest_config.suggest(
            ROOT / "examples" / "synthetic_dirty.csv",
            ROOT / "examples" / "synthetic_dictionary.md", "example-synthetic")
        self.assertEqual(cfg["fields"]["sample_id"]["kind"], "id")
        self.assertTrue(cfg["fields"]["sample_id"].get("id_field"))
        f = cfg["fields"]["conc_mgL"]
        self.assertEqual(f["kind"], "number")
        self.assertEqual(f["unit"], "mg/L")
        self.assertEqual(f["qc_min"], "0")
        self.assertEqual(f["qc_max"], "100")
        self.assertEqual(f["convert_to"]["unit"], "μg/mL")
        self.assertIn("L6", f["basis"])          # 依据带字典行号定位
        self.assertEqual(cfg["fields"]["measured_date"]["kind"], "date")
        self.assertEqual(cfg["fields"]["note"]["kind"], "text")
        self.assertIn("-999", cfg["missing_codes"])
        self.assertIn("<LOD", cfg["missing_codes"])

    def test_render_is_valid_python_config(self):
        cfg, _ = suggest_config.suggest(
            ROOT / "examples" / "synthetic_dirty.csv",
            ROOT / "examples" / "synthetic_dictionary.md", "example-synthetic")
        text = suggest_config.render_config(cfg)
        ns = {}
        exec(compile(text, "suggested.py", "exec"), ns)
        self.assertIn("CONFIG", ns)
        self.assertEqual(ns["CONFIG"]["case_id"], "example-synthetic")


class TestVerifyEvidence(unittest.TestCase):
    def test_verify_ok_then_tamper_detected(self):
        tmp = Path(tempfile.mkdtemp(prefix="sdc_ev_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        code = rc.main([str(ROOT / "examples" / "config_example.py"), "--workdir", str(tmp), "--strict"])
        self.assertEqual(code, 0)
        out = tmp / "out"
        res = verify_evidence.verify(out)
        self.assertTrue(res["all_ok"])
        self.assertGreater(res["checked"], 5)
        # 篡改 cleaned 表 → 证据链复验失败
        p = out / "cleaned_synthetic_dirty.csv"
        p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        res2 = verify_evidence.verify(out)
        self.assertFalse(res2["all_ok"])
        self.assertTrue(any(f["path"] == "cleaned_synthetic_dirty.csv" for f in res2["failed"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
