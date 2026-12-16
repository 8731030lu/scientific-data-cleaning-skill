#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_evidence.py — 复验 output 目录的 evidence_manifest.json（证据链）。

用法:
    python verify_evidence.py <out_dir>

读取 <out_dir>/evidence_manifest.json，逐个复核 artifacts 的 sha256 与字节数；
任一不一致返回退出码 1 并打印失败清单。
"""
import hashlib
import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(out_dir):
    out = Path(out_dir)
    mf = out / "evidence_manifest.json"
    if not mf.exists():
        return {"all_ok": False, "error": f"missing {mf}", "checked": 0, "failed": []}
    man = json.loads(mf.read_text(encoding="utf-8"))
    failed = []
    checked = 0
    for a in man.get("artifacts", []):
        p = out / a["path"]
        checked += 1
        if not p.exists():
            failed.append({"path": a["path"], "reason": "missing"})
            continue
        if p.stat().st_size != a.get("bytes") or sha256(p) != a.get("sha256"):
            failed.append({"path": a["path"], "reason": "hash_or_size_mismatch"})
    return {"all_ok": len(failed) == 0, "checked": checked, "failed": failed,
            "skill_version": man.get("skill_version"), "case_id": man.get("case_id")}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python verify_evidence.py <out_dir>")
        return 2
    res = verify(argv[0])
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("all_ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
