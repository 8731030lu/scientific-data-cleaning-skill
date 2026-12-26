#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_cleaning.py — 配置驱动的科研数据清洗流水线 (Skill v2.0)

用法:
    python run_cleaning.py <config.py> [--workdir DIR] [--strict]

config.py 定义 CONFIG 字典（字段见 examples/config_example.py）。

v2.0 相对 v1 的关键补强（对应 challenge-a0e888fa 的五类处理与复核要求）:
  1. 真实对账：输出 report_metrics.json，质量报告内嵌机器可读指标块；
     重读清洗表重算并逐项比对，--strict 不一致时退出码 4（不再空断言）。
  2. 确定性重跑：数据产物不含时间戳；易变元数据（时间/耗时/版本/命令）写入
     run_manifest.json；同一输入重复运行的数据产物 sha256 相同。
  3. 日期处理：显式格式解析 -> ISO 化；歧义日期标记 date_ambiguous 不猜；
     无时区不擅自附加时区；原值列保留。
  4. 异常值决策：物理上下限 + Tukey IQR + MAD 修正 z 诊断；outliers.csv 记录
     判据、决策（flag/drop/winsorize）、理由与依据；默认只 flag 不改值，
     drop/winsorize 必须由配置 basis_authorization 显式授权，且逐项留痕。
  5. 重复冲突：近似主键（空白/连字符/全角、可选时间窗）分组；组内字段冲突写入
     conflicts.csv（不同取值、保留行、保留理由）。
  6. 低检出限：识别 <LOD / <数值 并记录检出限；默认保持删失（不填补）；
     工单显式授权时才做 LOD/2 等替代并记 change_log。
  7. 配置 schema 校验、分隔符自动探测、反向换算验证、LOD/质量指标清单
     quality_issues.csv、证据清单 evidence_manifest.json。

六条总原则不变: 字典工单优先 / 不推断不填补 / 有改动必有记录 /
单一事实来源 / 可复跑 / 诚实失败。
运行环境: Python 3.9+，依赖 pandas；图表需 matplotlib（缺失时跳过并记录）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import time
import traceback
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation, getcontext
from pathlib import Path

SKILL_VERSION = "3.2.0"
getcontext().prec = 28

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


# ============================================================ 编码与读取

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


def sniff_sep(path: Path, encoding: str):
    """分隔符自动探测；失败回退逗号并记录。"""
    try:
        sample = Path(path).read_text(encoding=encoding, errors="replace")[:8192]
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter, "sniffed"
    except Exception:
        return ",", "default_comma"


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
        else:
            note = f"encoding={enc} (declared)"
        sep = spec.get("sep")
        if sep in (None, "", "auto"):
            if kind == "tsv":
                sep, sev = "\t", "tsv_default"
            else:
                sep, sev = sniff_sep(path, enc)
        else:
            sev = "declared"
        try:
            df = pd.read_csv(path, encoding=enc, sep=sep, dtype=str,
                             na_filter=False, keep_default_na=False, engine="python")
        except Exception:
            df = pd.read_csv(path, encoding=enc, sep="," if sep is None else sep, dtype=str,
                             na_filter=False, keep_default_na=False)
        note = f"kind=csv sep={sep!r}({sev}) " + note
    elif kind in ("xlsx", "xls"):
        raw = pd.read_excel(path, dtype=object, engine="openpyxl" if kind == "xlsx" else None,
                            sheet_name=spec.get("sheet", 0))
        for col in raw.columns:
            s = raw[col]
            mask = s.isna()
            s = s.astype(str)
            s[mask] = ""
            raw[col] = s
        df = raw
        note = f"kind={kind} sheet={spec.get('sheet', 0)!r}, 单元格按显示字符串读入, 空单元格记为 ''"
    elif kind in ("sqlite", "db"):
        query = spec.get("query")
        if not query:
            raise ValueError("sqlite 输入必须在 spec['query'] 中给出只读查询语句")
        uri = path.resolve().as_uri() + "?mode=ro"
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
        note = f"kind=sqlite query={query!r} (只读连接 mode=ro)"
    else:
        raise ValueError(f"未知输入 kind: {kind}")
    df.columns = [str(c).strip() for c in df.columns]
    return df, note


# ============================================================ 配置校验

VALID_FIELD_KEYS = {
    "kind", "id_field", "unit", "qc_min", "qc_max", "convert_to", "missing_codes",
    "missing_types", "missing_type", "lod_value", "lod_policy", "date_formats",
    "thousands", "decimal_comma", "outliers", "basis", "note",
}
VALID_INPUT_KINDS = {"csv", "tsv", "txt", "xlsx", "xls", "sqlite", "db"}
VALID_FIELD_KINDS = {"id", "number", "text", "date"}


def validate_config(cfg) -> tuple:
    """返回 (errors, warnings)。errors 非空则拒绝运行。"""
    errors, warnings = [], []
    if not isinstance(cfg, dict):
        return ["CONFIG 不是字典"], warnings
    for k in ("case_id", "inputs", "fields"):
        if k not in cfg:
            errors.append(f"缺少顶层键 CONFIG['{k}']")
    if not isinstance(cfg.get("inputs"), list) or not cfg.get("inputs"):
        errors.append("CONFIG['inputs'] 必须是非空列表")
    else:
        for i, sp in enumerate(cfg["inputs"]):
            if not isinstance(sp, dict) or "path" not in sp:
                errors.append(f"inputs[{i}] 缺少 path")
                continue
            k = sp.get("kind", "csv")
            if k not in VALID_INPUT_KINDS:
                errors.append(f"inputs[{i}].kind='{k}' 不在 {sorted(VALID_INPUT_KINDS)} 中")
            if k in ("sqlite", "db") and not sp.get("query"):
                errors.append(f"inputs[{i}](sqlite) 必须给出 query")
    if not isinstance(cfg.get("fields"), dict) or not cfg.get("fields"):
        errors.append("CONFIG['fields'] 必须是非空字典")
    else:
        for fname, fc in cfg["fields"].items():
            if not isinstance(fc, dict):
                errors.append(f"fields['{fname}'] 不是字典")
                continue
            kind = fc.get("kind", "text")
            if kind not in VALID_FIELD_KINDS:
                errors.append(f"fields['{fname}'].kind='{kind}' 不在 {sorted(VALID_FIELD_KINDS)} 中")
            for uk in fc:
                if uk not in VALID_FIELD_KEYS:
                    warnings.append(f"fields['{fname}'] 含未知键 '{uk}'（被忽略）")
            conv = fc.get("convert_to")
            if conv is not None:
                if not isinstance(conv, dict) or "unit" not in conv or "factor" not in conv:
                    errors.append(f"fields['{fname}'].convert_to 需要 {{'unit':..., 'factor':...}}")
                else:
                    try:
                        Decimal(str(conv["factor"]))
                    except InvalidOperation:
                        errors.append(f"fields['{fname}'].convert_to.factor 无法解析为数值")
                    if str(fc.get("unit", "")).strip().lower() in ("", "unknown", "未知"):
                        warnings.append(f"fields['{fname}'] 单位不明，convert_to 将被跳过（unit_uncertain）")
            for bound in ("qc_min", "qc_max", "lod_value"):
                if fc.get(bound) is not None:
                    try:
                        Decimal(str(fc[bound]))
                    except InvalidOperation:
                        errors.append(f"fields['{fname}'].{bound} 不是数值")
            outs = fc.get("outliers")
            if outs is not None and not isinstance(outs, dict):
                errors.append(f"fields['{fname}'].outliers 必须是字典")
    dd = cfg.get("dedupe")
    if dd is not None:
        if not isinstance(dd, dict):
            errors.append("CONFIG['dedupe'] 必须是字典")
        elif not dd.get("keys"):
            errors.append("CONFIG['dedupe'].keys 必须非空（否则请删除 dedupe 配置）")
    if not isinstance(cfg.get("charts", []), list):
        errors.append("CONFIG['charts'] 必须是列表")
    return errors, warnings


def normalize_outlier_cfg(fc: dict, warnings: list, fname: str) -> dict:
    """规范化 outliers 配置并执行授权规则：drop/winsorize 无授权则降级为 flag。"""
    o = dict(fc.get("outliers") or {})
    methods = o.get("methods", ["bounds", "iqr", "mad"])
    decision = o.get("decision", "flag")
    if decision not in ("flag", "drop", "winsorize"):
        warnings.append(f"fields['{fname}'].outliers.decision='{decision}' 无效，改用 flag")
        decision = "flag"
    if decision != "flag" and not str(o.get("basis_authorization", "")).strip():
        warnings.append(f"fields['{fname}'] 要求 decision={decision} 但缺少 basis_authorization（工单依据），已降级为 flag 并记入 uncertainty")
        o["_downgraded"] = True
        decision = "flag"
    o["methods"] = [m for m in methods if m in ("bounds", "iqr", "mad")] or ["bounds"]
    o["decision"] = decision
    o["iqr_k"] = Decimal(str(o.get("iqr_k", "1.5")))
    o["mad_threshold"] = Decimal(str(o.get("mad_threshold", "3.5")))
    o["basis_authorization"] = str(o.get("basis_authorization", ""))
    return o


# ============================================================ 数值工具

FULLWIDTH_DIGITS = {ord(c): ord(d) for c, d in zip("０１２３４５６７８９．＋－", "0123456789.+-")}
LOD_RE = re.compile(r"^[<＜]\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)$")
LOD_TOKENS = {"<LOD", "<LOQ", "<DL", "BDL", "低于检出限", "低于定量限"}
NOT_DETECTED_TOKENS = {"ND", "N.D.", "D.N.", "未检出", "NOT DETECTED", "NOT DETECTED."}


def parse_decimal(raw: str, thousands: str = None, decimal_comma: bool = False):
    """把字符串解析为 Decimal；失败返回 (None, 原因)。不猜值。"""
    s = (raw or "").strip()
    if s == "":
        return None, "empty"
    s = s.translate(FULLWIDTH_DIGITS)
    s = s.replace("\u00a0", "").replace(" ", "")
    if decimal_comma:
        s = s.replace(".", "").replace(",", ".")
    elif thousands:
        s = s.replace(thousands, "")
    try:
        return Decimal(s), None
    except InvalidOperation:
        return None, f"parse_error:{raw!r}"


def fmt_dec(d: Decimal) -> str:
    """Decimal -> 字符串: 保留全部有效位、去尾零、不用科学计数法。"""
    if d == 0:
        return "0"
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def round_stat(d: Decimal, places: int = 12) -> Decimal:
    """统计量显示值：保留至多 places 位小数，去除长尾；用于 mean/median/std。"""
    q = Decimal(1).scaleb(-places)
    try:
        r = d.quantize(q)
        return r if r == d else r
    except InvalidOperation:
        return d


def median_dec(vals):
    s = sorted(vals)
    n = len(s)
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / Decimal(2)


def quantile_dec(vals, q: Decimal):
    s = sorted(vals)
    n = len(s)
    if n == 1:
        return s[0]
    pos = Decimal(n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    if lo == hi:
        return s[lo]
    frac = pos - Decimal(lo)
    return s[lo] + (s[hi] - s[lo]) * frac


def lod_limit_from_value(v: str):
    """识别 '<0.05'/'<LOD' 形态中的数值检出限；无则返回 None。"""
    s = (v or "").strip()
    m = LOD_RE.match(s)
    if m:
        try:
            return Decimal(m.group(1))
        except InvalidOperation:
            return None
    return None


def normalize_key(s: str, flags, remove_chars) -> str:
    t = str(s or "")
    if "fullwidth" in flags:
        t = unicodedata.normalize("NFKC", t)
    if "units" in flags:
        t = canonicalize_units_in_text(t)
    t = t.strip()
    for ch in remove_chars or []:
        t = t.replace(ch, "")
    if "collapse_space" in flags:
        t = " ".join(t.split())
    if "casefold" in flags:
        t = t.casefold()
    return t


# ============================================================ v3: 单元格级编码/文本修复与单位别名

MOJI_INDICATORS = ("Ã", "Â", "â€", "Î", "Ï", "Ð", "ð", "\ufffd")
ZERO_WIDTH_CHARS = {"\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"}


def _cjk_count(s: str) -> int:
    return sum(1 for c in s if "\u4e00" <= c <= "\u9fff")


def _moji_indicator_count(s: str) -> int:
    return sum(s.count(k) for k in MOJI_INDICATORS)


def repair_mojibake(s: str):
    """单元格级乱码修复（证据级，最多 2 轮处理双重编码）。

    返回 (repaired, evidence|None)。候选变换：cp1252/latin-1 -> utf-8/gb18030。
    仅在候选解码成功、无替换符、无控制字符、乱码指标减少（或 CJK 增加）且长度不增时接受；
    GBK 方向要求 CJK 数 >=2 且 ASCII 字母不多于 CJK（避免把 Müller 之类的合法拉丁文本误修）。
    """
    cur = s
    chains = []
    for _ in range(2):
        best_utf8 = (None, None, 0)
        best_gbk = (None, None, 0)
        for src in ("cp1252", "latin-1"):
            try:
                b = cur.encode(src)
            except Exception:
                continue
            for dst in ("utf-8", "gb18030"):
                try:
                    t = b.decode(dst)
                except Exception:
                    continue
                if t == cur or "\ufffd" in t:
                    continue
                if any(ord(c) < 32 and c not in "\t\n\r" for c in t):
                    continue
                if dst == "gb18030":
                    if _cjk_count(t) < 2:
                        continue
                    if sum(1 for c in t if c.isascii() and c.isalpha()) > _cjk_count(t):
                        continue
                gain = (_moji_indicator_count(cur) - _moji_indicator_count(t)) * 3 \
                    + (_cjk_count(t) - _cjk_count(cur)) * 2
                if gain <= 0 or len(t) > len(cur):
                    continue
                if dst == "utf-8" and gain > best_utf8[2]:
                    best_utf8 = (t, f"{src}->{dst}", gain)
                elif dst == "gb18030" and gain > best_gbk[2]:
                    best_gbk = (t, f"{src}->{dst}", gain)
        # 优先 UTF-8 方向（可迭代修复双重编码）；仅当 UTF-8 方向无可行候选时才走 GB18030
        best = best_utf8 if best_utf8[0] is not None else best_gbk
        if best[0] is None:
            break
        cur = best[0]
        chains.append(best[1])
    if not chains:
        return s, None
    return cur, ";".join(chains)


def sanitize_text(s: str) -> str:
    """清除零宽字符、NBSP/全角空格，去除首尾空白。"""
    t = s.replace("\u00a0", " ").replace("\u3000", " ")
    for zw in ZERO_WIDTH_CHARS:
        t = t.replace(zw, "")
    return t.strip()


from units import (  # noqa: E402  (同目录模块，随 Skill 一起分发)
    CANONICAL_UNITS, UNIT_CANON_BY_KEY, UNIT_PHRASE_RE,
    canonical_unit, canonicalize_units_in_text, unit_conversion_factor, _unit_key,
)


# ============================================================ 读取主循环

def run(cfg: dict, workdir: Path, strict: bool = False, out_dir=None) -> int:
    import pandas as pd

    t0 = time.time()
    errors, warnings = validate_config(cfg)
    if errors:
        print("CONFIG 校验失败:")
        for e in errors:
            print("  - " + e)
        return 3
    for w in warnings:
        log("CONFIG 警告: " + w)

    out = Path(out_dir).resolve() if out_dir else workdir / "out"
    if out.exists() and any(out.iterdir()):
        backup = out.parent / f"{out.name}.backup.{datetime.now().strftime('%Y%m%d%H%M%S')}"
        try:
            shutil.move(str(out), str(backup))
            log(f"旧输出目录备份为 {backup}")
        except Exception as exc:
            log(f"旧输出目录备份失败（继续覆盖）: {exc}")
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
    # v3: 单位别名归一化（ug/mL -> μg/mL、mg l-1 -> mg/L、mg·L⁻¹ -> mg/L 等）
    unit_alias_notes = []
    for _fname, _fc in fields.items():
        if not isinstance(_fc, dict):
            continue
        if _fc.get("unit") is not None:
            _cu = canonical_unit(_fc.get("unit"))
            if _cu != _fc.get("unit"):
                unit_alias_notes.append({"field": _fname, "from": _fc.get("unit"), "to": _cu})
                _fc["unit"] = _cu
        _conv = _fc.get("convert_to")
        if isinstance(_conv, dict) and _conv.get("unit") is not None:
            _cu2 = canonical_unit(_conv.get("unit"))
            if _cu2 != _conv.get("unit"):
                _conv["unit"] = _cu2
    # v3: 逐表字段覆盖（table_fields）中的单位别名归一化
    table_fields_overrides = cfg.get("table_fields", {}) or {}
    for _tname, _tf in table_fields_overrides.items():
        if not isinstance(_tf, dict):
            continue
        for _fname, _fc in _tf.items():
            if not isinstance(_fc, dict):
                continue
            if _fc.get("unit") is not None:
                _cu = canonical_unit(_fc.get("unit"))
                if _cu != _fc.get("unit"):
                    unit_alias_notes.append({"table": _tname, "field": _fname,
                                             "from": _fc.get("unit"), "to": _cu})
                    _fc["unit"] = _cu
            _conv = _fc.get("convert_to")
            if isinstance(_conv, dict) and _conv.get("unit") is not None:
                _cu2 = canonical_unit(_conv.get("unit"))
                if _cu2 != _conv.get("unit"):
                    _conv["unit"] = _cu2
    if unit_alias_notes:
        log(f"单位别名归一化: {unit_alias_notes}")
    missing_codes = set(cfg.get("missing_codes", ["", "NA", "N/A", "null", "NULL", "None"]))
    dedupe_cfg = cfg.get("dedupe", None)
    charts_cfg = cfg.get("charts", [])
    workorder = cfg.get("workorder", [])
    seed = cfg.get("seed", 0)

    log(f"case_id={case_id} skill_version={SKILL_VERSION} 开始")
    log(f"python={sys.version.split()[0]} pandas={pd.__version__}")

    rules = []
    change_log = []
    dropped_rows = []
    outlier_rows = []
    conflict_rows = []
    failures = []
    uncertainties = []
    input_info = []
    all_metrics = {"skill_version": SKILL_VERSION, "case_id": case_id, "tables": {}}

    # ---- Step A: 读入全部输入表
    frames = {}
    for i, spec in enumerate(cfg.get("inputs", [])):
        name = spec.get("name", f"table{i+1}")
        in_path = Path(spec["path"])
        if not in_path.is_absolute():
            in_path = base_dir / in_path
        log(f"读取输入 {name}: {in_path}")
        if not in_path.exists():
            failures.append({"step": "read", "input": name, "error": f"file not found: {in_path}"})
            log(f"  文件不存在: {in_path}")
            continue
        h = sha256(in_path)
        input_info.append({"name": name, "path": spec["path"], "sha256": h,
                           "bytes": in_path.stat().st_size})
        log(f"  sha256({name}) = {h}")
        try:
            df, note = read_table(spec, base_dir)
        except Exception as exc:
            failures.append({"step": "read", "input": name, "error": str(exc)})
            log(f"  读取失败: {exc} (记入 failures，继续其余输入)")
            continue
        log(f"  {note}; shape={df.shape}; columns={list(df.columns)}")
        for col in df.columns:
            declared_cols = set(fields) | set((table_fields_overrides.get(name, {}) or {}).keys())
            if col not in declared_cols:
                rules.append({"table": name, "rule_id": "unmapped-col", "field": col,
                              "action": "preserve_untouched",
                              "params": "字段未在 fields 配置中声明，原样保留不解析",
                              "basis": "dictionary/fields 未声明", "affected_rows": len(df)})
        frames[name] = df

    if not frames:
        log("无可用输入表，产出空交付物（status=partial）")
        _write_empty_outputs(out, case_id, failures, warnings)
        return 2

    # ---- Step B: 逐表清洗
    for name, df in frames.items():
        log(f"清洗表 {name} (行数 {len(df)})")
        df = df.copy()
        # v3: 合并全局 fields 与本表 table_fields 覆盖（允许不同表同名字段不同单位/规则）
        tfields = _merged_fields_for_table(fields, cfg, name)
        n_rows_in = len(df)
        n_cols_in = len(df.columns)
        id_field = next((f for f, c in tfields.items() if c.get("id_field") and f in df.columns), None)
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

        table_metrics = {
            "rows_in": n_rows_in, "rows_out": None, "cols_in": n_cols_in, "cols_out": None,
            "fields": {}, "duplicates": {"groups": 0, "dropped_rows": 0, "conflicts": 0},
            "dropped_rows": 0, "outliers_total": 0, "charts": [],
        }

        for ua in unit_alias_notes:
            if ua.get("table") not in (None, name):
                continue
            rules.append({"table": name, "rule_id": f"unit-alias-{ua['field']}", "field": ua["field"],
                          "action": "unit_alias_normalize", "params": f"{ua['from']} -> {ua['to']}",
                          "basis": "unit alias table (reference/unit_aliases.csv)", "affected_rows": 0})

        # ---- 0) 单元格级编码/文本修复（乱码、零宽字符、NBSP/全角空格）
        for field, fc in tfields.items():
            if field not in df.columns:
                continue
            orig = df[field].tolist()
            n_moji = n_ws = 0
            raw_col, flag_col = f"{field}__raw", f"{field}__repair_flag"
            for i, raw_v in enumerate(orig):
                sv = "" if raw_v is None else str(raw_v)
                base_t = sanitize_text(sv)
                repaired, chain = repair_mojibake(base_t)
                cleaned_t = sanitize_text(repaired)
                if cleaned_t == sv:
                    continue
                if raw_col not in df.columns:
                    df[raw_col] = orig
                    df[flag_col] = ""
                df.at[i, field] = cleaned_t
                if chain:
                    df.at[i, flag_col] = f"encoding_repair:{chain}"
                    log_change(i, field, sv, cleaned_t, "encoding_repair", f"enc-{field}",
                               f"mojibake指标 {_moji_indicator_count(sv)}->{_moji_indicator_count(cleaned_t)}; chain={chain}")
                    n_moji += 1
                else:
                    df.at[i, flag_col] = "whitespace_normalize"
                    log_change(i, field, sv, cleaned_t, "whitespace_normalize", f"ws-{field}",
                               "零宽字符/NBSP/首尾空白清理")
                    n_ws += 1
            fm = table_metrics["fields"].setdefault(field, {})
            fm["text_repairs"] = {"encoding_repair": n_moji, "whitespace_normalize": n_ws}
            if n_moji or n_ws:
                rules.append({"table": name, "rule_id": f"enc-{field}", "field": field,
                              "action": "text_repair",
                              "params": f"encoding_repair={n_moji} whitespace_normalize={n_ws}",
                              "basis": fc.get("basis", ""), "affected_rows": n_moji + n_ws})

        # ---- 1) 缺失值标注（不填补）
        for field, fc in tfields.items():
            if field not in df.columns:
                rules.append({"table": name, "rule_id": f"miss-{field}", "field": field,
                              "action": "missing_mark", "params": "字段不在表中",
                              "basis": fc.get("basis", ""), "affected_rows": 0})
                table_metrics["fields"].setdefault(field, {})["missing"] = {"count": 0, "rate_pct": "0.00", "by_type": {}}
                continue
            codes = set(fc.get("missing_codes", [])) | missing_codes
            missing_types = fc.get("missing_types", {})
            default_type = fc.get("missing_type", "录入缺失")
            mcol = f"{field}__missing_type"
            df[mcol] = ""
            lod_col = f"{field}__lod_limit"
            if fc.get("kind") == "number":
                df[lod_col] = ""
            n_missing = 0
            by_type = {}
            lod_vals = []
            lod_policy = fc.get("lod_policy") or {}
            for i, v in enumerate(df[field]):
                sv = v if isinstance(v, str) else str(v)
                is_num = fc.get("kind") == "number"
                up = sv.strip().upper()
                mtype = None
                lod_lim = None
                explicit_codes = codes | set(missing_types.keys())
                if (sv in explicit_codes or sv.strip() in explicit_codes or sv.strip() == ""
                        or (is_num and (up in LOD_TOKENS or up in NOT_DETECTED_TOKENS))):
                    mtype = missing_types.get(sv, missing_types.get(sv.strip(), default_type))
                    if is_num:
                        lod_lim = lod_limit_from_value(sv)
                    # 未显式配置映射时的语义默认（仅数值字段；与 reference/missing_value_codes.md 一致）
                    if is_num and sv not in missing_types and sv.strip() not in missing_types:
                        if up in LOD_TOKENS:
                            mtype = "低于检出限"
                        elif up in NOT_DETECTED_TOKENS:
                            mtype = "未检测"
                elif is_num and LOD_RE.match(sv.strip()):
                    mtype = "低于检出限"
                    lod_lim = lod_limit_from_value(sv)
                if mtype is None:
                    continue
                df.at[i, mcol] = mtype
                by_type[mtype] = by_type.get(mtype, 0) + 1
                n_missing += 1
                if lod_lim is not None:
                    lod_vals.append(fmt_dec(lod_lim))
                    if fc.get("kind") == "number":
                        df.at[i, lod_col] = fmt_dec(lod_lim)
                if sv != "":
                    log_change(i, field, sv, "", "missing_mark", f"miss-{field}", fc.get("basis", ""))
                # LOD 替代：仅当工单显式授权（authorized_by 非空）且 policy 给出时才执行
                if mtype == "低于检出限" and lod_lim is not None and lod_policy.get("authorized_by"):
                    mode = str(lod_policy.get("mode", "keep"))
                    if mode != "keep" and f"{field}__num" in df.columns:
                        pass  # 在数值列建立后处理（见下方），此处先记录
            table_metrics["fields"].setdefault(field, {})["missing"] = {
                "count": n_missing,
                "rate_pct": None,  # 行数确定后填
                "by_type": dict(sorted(by_type.items())),
                "lod_values": sorted(set(lod_vals)),
            }
            rules.append({"table": name, "rule_id": f"miss-{field}", "field": field,
                          "action": "missing_mark",
                          "params": f"codes={sorted(codes)[:8]}{'...' if len(codes) > 8 else ''} default_type={default_type}",
                          "basis": fc.get("basis", ""), "affected_rows": n_missing})

        # ---- 2) 数值解析 + 单位换算（不修改源列）
        lod_substitutions = {}
        for field, fc in tfields.items():
            if field not in df.columns or fc.get("kind") != "number":
                continue
            num_col, err_col, unit_col = f"{field}__num", f"{field}__parse_flag", f"{field}__unit"
            df[num_col] = ""
            df[err_col] = ""
            df[unit_col] = str(fc.get("unit", ""))
            conv = fc.get("convert_to")
            conv_col = f"{field}__{conv['unit']}" if conv else None
            if conv_col:
                df[conv_col] = ""
            thousands = fc.get("thousands")
            decimal_comma = bool(fc.get("decimal_comma", False))
            n_parse_err = 0
            n_conv = 0
            roundtrip_ok = True
            unit_ok = str(fc.get("unit", "")).strip().lower() not in ("", "unknown", "未知")
            if conv and not unit_ok:
                uncertainties.append({"field": field, "issue": "unit_uncertain",
                                      "detail": "字段单位不明，跳过单位换算（不猜因子）"})
            for i, v in enumerate(df[field]):
                mtype = df.at[i, f"{field}__missing_type"]
                if mtype:
                    # LOD 替代仅在工单显式授权时执行
                    lod_policy = fc.get("lod_policy") or {}
                    if mtype == "低于检出限" and lod_policy.get("authorized_by"):
                        mode = str(lod_policy.get("mode", "keep"))
                        lim_s = str(df.at[i, f"{field}__lod_limit"] if f"{field}__lod_limit" in df.columns else "")
                        if not lim_s:
                            lim_s = str(lod_policy.get("lod_value", fc.get("lod_value", "")) or "")
                        lim, _ = parse_decimal(lim_s) if lim_s else (None, "none")
                        if mode == "half_lod" and lim is not None:
                            sub = lim / Decimal(2)
                            df.at[i, num_col] = fmt_dec(sub)
                            log_change(i, field, v, fmt_dec(sub), "lod_substitute",
                                       f"lod-{field}",
                                       f"工单授权: {lod_policy.get('authorized_by')}; mode=half_lod; LOD={fmt_dec(lim)}")
                            n_sub = lod_substitutions.get(field, 0) + 1
                            lod_substitutions[field] = n_sub
                    continue
                d, err = parse_decimal(v, thousands, decimal_comma)
                if err:
                    df.at[i, err_col] = err
                    log_change(i, field, v, v, "parse_error", f"num-{field}", fc.get("basis", ""))
                    n_parse_err += 1
                    continue
                df.at[i, num_col] = fmt_dec(d)
                if conv and unit_ok:
                    try:
                        factor = Decimal(str(conv["factor"]))
                        d2 = d * factor
                    except Exception as exc:
                        failures.append({"step": "convert", "field": field, "row": id_label(i), "error": str(exc)})
                        continue
                    df.at[i, conv_col] = fmt_dec(d2)
                    # 反向换算验证（可逆性）
                    try:
                        back = d2 / factor
                        rt = (back == d)
                    except Exception:
                        rt = False
                    roundtrip_ok = roundtrip_ok and rt
                    log_change(i, field, f"{v} {fc.get('unit', '')}",
                               f"{fmt_dec(d2)} {conv['unit']}", "unit_convert",
                               f"conv-{field}", f"{fc.get('basis', '')}; factor={conv['factor']}")
                    n_conv += 1
            fm = table_metrics["fields"].setdefault(field, {})
            fm["parse_errors"] = n_parse_err
            fm["conversions"] = None
            if conv and unit_ok:
                fm["conversions"] = {"from_unit": fc.get("unit"), "to_unit": conv["unit"],
                                     "factor": str(conv["factor"]), "n": n_conv,
                                     "roundtrip_ok": bool(roundtrip_ok)}
            elif conv and not unit_ok:
                fm["conversions"] = {"from_unit": fc.get("unit"), "to_unit": conv["unit"],
                                     "factor": str(conv["factor"]), "n": 0, "roundtrip_ok": None,
                                     "skipped": "unit_uncertain"}
            if lod_substitutions.get(field):
                fm["lod_substitutions"] = lod_substitutions[field]
            rules.append({"table": name, "rule_id": f"num-{field}", "field": field, "action": "numeric_parse",
                          "params": f"unit={fc.get('unit')} thousands={thousands!r} decimal_comma={decimal_comma}",
                          "basis": fc.get("basis", ""), "affected_rows": n_parse_err})
            if conv and unit_ok:
                rules.append({"table": name, "rule_id": f"conv-{field}", "field": field, "action": "unit_convert",
                              "params": f"{fc.get('unit')} -> {conv['unit']} factor={conv['factor']} roundtrip_ok={roundtrip_ok}",
                              "basis": fc.get("basis", ""), "affected_rows": n_conv})

        # ---- 3) 日期解析（ISO 化；歧义不猜）
        for field, fc in tfields.items():
            if field not in df.columns or fc.get("kind") != "date":
                continue
            fmts = fc.get("date_formats") or [
                "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d %H:%M:%S",
                "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y",
            ]
            iso_col, flag_col = f"{field}__iso", f"{field}__date_flag"
            df[iso_col] = ""
            df[flag_col] = ""
            n_ok = n_amb = n_bad = 0
            for i, v in enumerate(df[field]):
                if df.at[i, f"{field}__missing_type"]:
                    continue
                sv = str(v).strip()
                results = set()
                for f in fmts:
                    try:
                        results.add(datetime.strptime(sv, f).isoformat())
                    except ValueError:
                        pass
                try:
                    results.add(datetime.fromisoformat(sv.replace("Z", "+00:00")).isoformat())
                except ValueError:
                    pass
                if len(results) == 1:
                    r = next(iter(results))
                    df.at[i, iso_col] = r
                    n_ok += 1
                    log_change(i, field, sv, r, "date_normalize", f"date-{field}", fc.get("basis", ""))
                elif len(results) > 1:
                    df.at[i, flag_col] = "date_ambiguous:" + "|".join(sorted(results)[:3])
                    n_amb += 1
                    log_change(i, field, sv, sv, "date_ambiguous", f"date-{field}",
                               f"{fc.get('basis', '')}; 多格式可解析且结果不同，保持原值不猜")
                else:
                    df.at[i, flag_col] = "date_unparsed"
                    n_bad += 1
                    log_change(i, field, sv, sv, "date_unparsed", f"date-{field}", fc.get("basis", ""))
            fm = table_metrics["fields"].setdefault(field, {})
            fm["date"] = {"parsed": n_ok, "ambiguous": n_amb, "unparsed": n_bad}
            rules.append({"table": name, "rule_id": f"date-{field}", "field": field, "action": "date_normalize",
                          "params": f"formats={len(fmts)} parsed={n_ok} ambiguous={n_amb} unparsed={n_bad}",
                          "basis": fc.get("basis", ""), "affected_rows": n_ok})

        # ---- 4) 去重（近似主键 + 组内冲突）
        if dedupe_cfg:
            keys = [k for k in dedupe_cfg.get("keys", []) if k in df.columns]
            if keys:
                norm_flags = dedupe_cfg.get("key_norm", ["strip", "casefold", "fullwidth"])
                remove_chars = dedupe_cfg.get("remove_chars", [])
                keep_rule = dedupe_cfg.get("keep", "most_complete")
                basis = dedupe_cfg.get("basis", "")

                def row_base_key(i):
                    return "|".join(normalize_key(df.at[i, k], norm_flags, remove_chars) for k in keys)

                # 可选时间窗聚类：time_field 为已解析为 ISO 的日期字段
                time_field = dedupe_cfg.get("time_field")
                time_window = dedupe_cfg.get("time_window_seconds")
                group_of = {}
                group_counter = 0
                if time_field and time_window is not None and time_field in df.columns \
                        and f"{time_field}__iso" in df.columns:
                    win = float(time_window)
                    buckets = {}
                    for i in range(len(df)):
                        buckets.setdefault(row_base_key(i), []).append(i)
                    for bk, idxs in buckets.items():
                        timed = []
                        for i in idxs:
                            iso = df.at[i, f"{time_field}__iso"]
                            try:
                                t = datetime.fromisoformat(iso).timestamp()
                            except Exception:
                                t = None
                            timed.append((t, i))
                        timed.sort(key=lambda x: (x[0] is None, x[0] if x[0] is not None else 0, x[1]))
                        anchor = None
                        for t, i in timed:
                            if anchor is None or t is None or (t - anchor) > win:
                                group_counter += 1
                                anchor = t
                            group_of[i] = f"{bk}#w{group_counter}"
                else:
                    for i in range(len(df)):
                        group_of[i] = row_base_key(i)
                groups, order = {}, []
                for i in range(len(df)):
                    g = group_of[i]
                    if g not in groups:
                        groups[g] = []
                        order.append(g)
                    groups[g].append(i)
                df["__key_norm__"] = [group_of[i] for i in range(len(df))]
                n_groups = 0
                n_conflicts = 0
                for g in order:
                    idxs = groups[g]
                    if len(idxs) == 1:
                        continue
                    n_groups += 1
                    if keep_rule == "most_complete":
                        def score(i):
                            return sum(1 for c in tfields
                                       if c in df.columns and df.at[i, c] not in ("", None))
                        keeper = max(idxs, key=score)  # max() 并列时取先出现者
                    elif keep_rule == "last":
                        keeper = idxs[-1]
                    else:  # first
                        keeper = idxs[0]
                    # 组内字段冲突检测（数值字段按数值等价比较：12.5 == 12.500 不算冲突）
                    compare_fields = dedupe_cfg.get("compare_fields") or [
                        f for f in tfields if f in df.columns and f not in keys]
                    for f in compare_fields:
                        if f not in df.columns:
                            continue

                        def _cval(i):
                            raw_v = str(df.at[i, f]).strip()
                            if tfields.get(f, {}).get("kind") == "number" and raw_v != "":
                                d_, e_ = parse_decimal(raw_v, tfields[f].get("thousands"),
                                                       bool(tfields[f].get("decimal_comma", False)))
                                if d_ is not None:
                                    return fmt_dec(d_)
                            return raw_v
                        vals = [_cval(i) for i in idxs]
                        distinct = sorted(set(vals))
                        if len(distinct) > 1:
                            n_conflicts += 1
                            conflict_rows.append({
                                "table": name, "group_key": g, "field": f,
                                "values_json": json.dumps(vals, ensure_ascii=False),
                                "distinct_values_json": json.dumps(distinct, ensure_ascii=False),
                                "kept_row": id_label(keeper), "kept_value": str(df.at[keeper, f]),
                                "decision": f"kept_row_by_{keep_rule}",
                                "needs_review": "yes" if all(v != "" for v in distinct) else "no",
                                "basis": basis,
                            })
                    for i in idxs:
                        if i == keeper:
                            log_change(i, "__dedupe__", f"group={g}", "keep", "dedupe_keep", "dedupe", basis)
                        else:
                            dropped_rows.append({"row_id": id_label(i), "internal_id": rid(i), "table": name,
                                                 "group_key": g, "duplicate_of": id_label(keeper),
                                                 "reason": "duplicate", "keep_rule": keep_rule, "basis": basis})
                rules.append({"table": name, "rule_id": "dedupe", "field": ",".join(keys),
                              "action": "deduplicate",
                              "params": f"keys={keys} keep={keep_rule} norm={norm_flags} remove={remove_chars} time_window={time_window}",
                              "basis": basis, "affected_rows": n_groups})
                table_metrics["duplicates"]["groups"] = n_groups
                table_metrics["duplicates"]["conflicts"] = n_conflicts
                drop_ids = [d["internal_id"] for d in dropped_rows if d["table"] == name and d["reason"] == "duplicate"]
                table_metrics["duplicates"]["dropped_rows"] = len(drop_ids)
                df = df[~df["__row_id__"].isin(drop_ids)].reset_index(drop=True)

        # ---- 5) 异常值 / QC 决策（物理上下限 + IQR + MAD）
        outlier_drop_ids = []
        for field, fc in tfields.items():
            if field not in df.columns or fc.get("kind") != "number":
                continue
            ocfg = normalize_outlier_cfg(fc, warnings, field)
            if ocfg.get("_downgraded"):
                uncertainties.append({"field": field, "issue": "outlier_decision_downgraded",
                                      "detail": "配置要求 drop/winsorize 但无 basis_authorization（工单授权），已降级为 flag"})
            num_col = f"{field}__num"
            vals_map = {}
            for i, v in enumerate(df[num_col]):
                if v == "":
                    continue
                try:
                    vals_map[i] = Decimal(v)
                except InvalidOperation:
                    continue
            vals = list(vals_map.values())
            if not vals:
                fm = table_metrics["fields"].setdefault(field, {})
                fm["outliers"] = {"flagged": 0, "dropped": 0, "winsorized": 0}
                continue
            q1 = quantile_dec(vals, Decimal("0.25"))
            q3 = quantile_dec(vals, Decimal("0.75"))
            iqr = q3 - q1
            k = ocfg["iqr_k"]
            lo_f, hi_f = q1 - k * iqr, q3 + k * iqr
            med = median_dec(vals)
            mads = [abs(x - med) for x in vals]
            mad = median_dec(mads)
            qmin = Decimal(str(fc["qc_min"])) if fc.get("qc_min") is not None else None
            qmax = Decimal(str(fc["qc_max"])) if fc.get("qc_max") is not None else None
            decision = ocfg["decision"]
            auth = ocfg["basis_authorization"]
            methods_enabled = ocfg["methods"]
            flag_col = f"flag_{field}"
            if flag_col not in df.columns:
                df[flag_col] = ""
            clean_col = f"{field}__clean"
            df[clean_col] = df[num_col]
            wins_col = f"{field}__winsorized"
            df[wins_col] = ""
            flagged = dropped_n = wins_n = 0
            for i, x in vals_map.items():
                trig = []
                crit = []
                if "bounds" in methods_enabled:
                    if (qmin is not None and x < qmin) or (qmax is not None and x > qmax):
                        trig.append("bounds")
                        crit.append(f"bounds[{fmt_dec(qmin) if qmin is not None else '-inf'},{fmt_dec(qmax) if qmax is not None else '+inf'}]")
                if "iqr" in methods_enabled and iqr > 0:
                    if x < lo_f or x > hi_f:
                        trig.append("iqr")
                        crit.append(f"iqr[{fmt_dec(lo_f)},{fmt_dec(hi_f)}]")
                if "mad" in methods_enabled and mad > 0:
                    mz = Decimal("0.6745") * (x - med) / mad
                    if abs(mz) > ocfg["mad_threshold"]:
                        trig.append("mad")
                        crit.append(f"mad_z={fmt_dec(mz.quantize(Decimal('0.01')))}")
                if not trig:
                    continue
                flagged += 1
                flag_col = f"flag_{field}"
                df.at[i, flag_col] = "outlier(" + ";".join(trig) + ")"
                rationale = f"触发 {';'.join(trig)} 判据；"
                if decision == "flag":
                    rationale += "默认仅标记、保留原值（不删除不盖帽）"
                elif decision == "drop":
                    rationale += f"按工单授权剔除（授权: {auth}）"
                elif decision == "winsorize":
                    rationale += f"按工单授权盖帽（授权: {auth}）"
                outlier_rows.append({
                    "table": name, "row_id": id_label(i), "field": field,
                    "raw_value": str(df.at[i, field]), "numeric_value": fmt_dec(x),
                    "methods": ";".join(trig), "criterion": ";".join(crit),
                    "decision": decision, "rationale": rationale,
                    "basis": f"{fc.get('basis', '')}; outliers.basis={ocfg.get('basis', '')}",
                })
                if decision == "drop":
                    outlier_drop_ids.append(rid(i))
                    dropped_n += 1
                    dropped_rows.append({"row_id": id_label(i), "internal_id": rid(i), "table": name,
                                         "group_key": "", "duplicate_of": "",
                                         "reason": f"outlier:{field}", "keep_rule": "", "basis": auth})
                    log_change(i, field, fmt_dec(x), "", "outlier_drop", f"outlier-{field}",
                               f"{auth}; 判据={'/'.join(trig)}")
                elif decision == "winsorize":
                    lows = []
                    highs = []
                    if "bounds" in trig:
                        if qmin is not None:
                            lows.append(qmin)
                        if qmax is not None:
                            highs.append(qmax)
                    if "iqr" in trig:
                        if x < lo_f:
                            lows.append(lo_f)
                        if x > hi_f:
                            highs.append(hi_f)
                    clipped = x
                    if lows:
                        clipped = max(clipped, max(lows))
                    if highs:
                        clipped = min(clipped, min(highs))
                    df.at[i, wins_col] = fmt_dec(clipped)
                    df.at[i, clean_col] = fmt_dec(clipped)
                    wins_n += 1
                    log_change(i, field, fmt_dec(x), fmt_dec(clipped), "winsorize", f"outlier-{field}",
                               f"{auth}; 判据={'/'.join(trig)}")
            if dropped_n:
                df = df[~df["__row_id__"].isin(outlier_drop_ids)].reset_index(drop=True)
            fm = table_metrics["fields"].setdefault(field, {})
            fm["outliers"] = {"flagged": flagged, "dropped": dropped_n, "winsorized": wins_n}
            rules.append({"table": name, "rule_id": f"qc-{field}", "field": field, "action": "outlier_qc",
                          "params": f"methods={methods_enabled} qc_min={fc.get('qc_min')} qc_max={fc.get('qc_max')} "
                                    f"iqr_k={fmt_dec(k)} mad_threshold={fmt_dec(ocfg['mad_threshold'])} decision={decision}",
                          "basis": f"{fc.get('basis', '')}; outliers.basis={ocfg.get('basis', '')}",
                          "affected_rows": flagged})

        # ---- 6) 描述性统计（仅清洗后非缺失有效记录；不推断总体）
        for field, fc in tfields.items():
            if fc.get("kind") != "number" or f"{field}__num" not in df.columns:
                continue
            clean_col = f"{field}__clean"
            use_col = clean_col if clean_col in df.columns else f"{field}__num"
            vals = []
            for v in df[use_col]:
                if v == "":
                    continue
                try:
                    vals.append(Decimal(v))
                except InvalidOperation:
                    continue
            fm = table_metrics["fields"].setdefault(field, {})
            if vals:
                total = sum(vals, Decimal(0))
                n = len(vals)
                mean = total / Decimal(n)
                med = median_dec(vals)
                if n >= 2:
                    var = sum(((x - mean) ** 2 for x in vals), Decimal(0)) / Decimal(n - 1)
                    std_s = var.sqrt()
                    std_s_str = fmt_dec(std_s)
                else:
                    std_s_str = None
                fm["stats"] = {
                    "n_valid": n, "n_missing": fm.get("missing", {}).get("count", 0),
                    "mean": fmt_dec(round_stat(mean)), "median": fmt_dec(round_stat(med)),
                    "min": fmt_dec(min(vals)), "max": fmt_dec(max(vals)),
                    "sum": fmt_dec(total), "std_sample": (fmt_dec(round_stat(std_s)) if std_s_str else None),
                    "unit": fc.get("unit", ""),
                    "assumption": "基于清洗后非缺失有效记录；未填补；未对聚合表推断总体参数",
                }
            else:
                fm["stats"] = {"n_valid": 0, "n_missing": fm.get("missing", {}).get("count", 0),
                               "mean": None, "median": None, "min": None, "max": None,
                               "sum": None, "std_sample": None, "unit": fc.get("unit", ""),
                               "assumption": "无有效数值记录"}

        # ---- 7) 最终行数、缺失率、质量指标
        n_out = len(df)
        table_metrics["rows_out"] = n_out
        table_metrics["cols_out"] = len([c for c in df.columns if not c.startswith("__")])
        table_metrics["dropped_rows"] = len([d for d in dropped_rows if d["table"] == name])
        table_metrics["outliers_total"] = len([o for o in outlier_rows if o["table"] == name])
        for field, fm in table_metrics["fields"].items():
            if "missing" in fm:
                cnt = fm["missing"]["count"]
                fm["missing"]["rate_pct"] = f"{(cnt / n_out * 100):.2f}" if n_out else "0.00"
            if "outliers" in fm and fm["outliers"]["flagged"] == 0:
                fm["outliers"] = {"flagged": 0, "dropped": 0, "winsorized": 0}

        # ---- 8) 写清洗表
        clean_cols = [c for c in df.columns if not c.startswith("__")]
        clean_path = out / f"cleaned_{name}.csv"
        df[clean_cols].to_csv(clean_path, index=False, encoding="utf-8")
        log(f"清洗表已写: {clean_path} ({len(df)} 行)")

        # ---- 9) 图表（数据来自清洗表）
        chart_infos = _make_charts(df, charts_cfg, out / "charts", name)
        table_metrics["charts"] = chart_infos

        all_metrics["tables"][name] = table_metrics

    # ---- Step B2: 跨表主键对齐（仅在配置 cross_table 时执行）
    cross_res = _cross_table_align(out, cfg, fields, list(all_metrics["tables"].keys()))
    if cross_res:
        all_metrics["cross_table"] = cross_res

    # ---- Step C: 汇总与公共产出物
    summary = {
        "rows_in": sum(t["rows_in"] for t in all_metrics["tables"].values()),
        "rows_out": sum(t["rows_out"] for t in all_metrics["tables"].values()),
        "missing_cells": sum(f.get("missing", {}).get("count", 0)
                             for t in all_metrics["tables"].values() for f in t["fields"].values()),
        "parse_errors": sum(f.get("parse_errors", 0)
                            for t in all_metrics["tables"].values() for f in t["fields"].values()),
        "outliers_flagged": sum(t["outliers_total"] for t in all_metrics["tables"].values()),
        "duplicates_dropped": sum(t["duplicates"]["dropped_rows"] for t in all_metrics["tables"].values()),
        "conflicts": len(conflict_rows),
        "text_repairs": sum(f.get("text_repairs", {}).get("encoding_repair", 0)
                            + f.get("text_repairs", {}).get("whitespace_normalize", 0)
                            for t in all_metrics["tables"].values() for f in t["fields"].values()),
        "cross_table_conflicts": (cross_res or {}).get("conflicts_total", 0),
        "cell_changes": len(change_log),
    }
    all_metrics["summary"] = summary

    _write_csv(out / "rules.csv",
               ["table", "rule_id", "field", "action", "params", "basis", "affected_rows"], rules)
    _write_csv(out / "change_log.csv",
               ["row_id", "table", "field", "raw_value", "new_value", "action", "rule_id", "basis"], change_log)
    _write_csv(out / "dropped.csv",
               ["row_id", "table", "group_key", "duplicate_of", "reason", "keep_rule", "basis"], dropped_rows)
    _write_csv(out / "outliers.csv",
               ["table", "row_id", "field", "raw_value", "numeric_value", "methods", "criterion",
                "decision", "rationale", "basis"], outlier_rows)
    _write_csv(out / "conflicts.csv",
               ["table", "group_key", "field", "values_json", "distinct_values_json", "kept_row",
                "kept_value", "decision", "needs_review", "basis"], conflict_rows)
    _write_csv(out / "quality_issues.csv",
               ["table", "field", "issue_type", "count", "rate_pct", "action", "basis"],
               _build_quality_issues(all_metrics, fields, dropped_rows, conflict_rows, outlier_rows, change_log))

    # 质量报告（内嵌机器可读指标块）+ report_metrics.json
    report_text = _build_report(all_metrics, fields, failures, warnings, uncertainties)
    (out / "quality_report.md").write_text(report_text, encoding="utf-8")
    (out / "report_metrics.json").write_text(
        json.dumps(all_metrics, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    # 真实对账：重读清洗表重算并比对报告内嵌指标 + report_metrics.json
    recon = reconcile_outputs(out, all_metrics)
    (out / "report_reconciliation.json").write_text(
        json.dumps(recon, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    if recon["all_match"]:
        log(f"报告-表格对账通过 ({recon['n_checks']} 项检查)")
    else:
        log(f"警告: 对账不一致 {recon['mismatches']}")

    # 结果与证据
    _write_result_json(out, case_id, failures, uncertainties, summary, input_info, change_log, all_metrics)
    # 工单指定输出（此时核心报告/result 均已存在；随后更新 result 的工作单摘要）
    if cfg.get("workorder_spec") or cfg.get("workorder_outputs"):
        try:
            import workorder_spec
            alias_map = workorder_spec.build_field_aliases(fields, cfg.get("table_fields"))
            wo_res = workorder_spec.apply_workorder_outputs(
                out, cfg.get("workorder_spec"), list(all_metrics["tables"].keys()),
                SKILL_VERSION, explicit=cfg.get("workorder_outputs"), field_aliases=alias_map)
            if wo_res:
                _update_result_json_workorder(out)
                log(f"工单输出: requested={len(wo_res.get('requested', []))} "
                    f"satisfied={len(wo_res.get('satisfied', []))} "
                    f"already={len(wo_res.get('already_present', []))} "
                    f"unresolved={len(wo_res.get('unresolved', []))}")
        except Exception as exc:
            failures.append({"step": "workorder_outputs", "error": str(exc)})
    _apply_output_contract(out, cfg.get("case_json"), base_dir)
    _write_evidence_manifest(out, case_id, input_info)
    _write_run_manifest(out, cfg, workorder, failures, seed, t0, warnings)

    if strict and not recon["all_match"]:
        log("--strict: 对账不一致，退出码 4")
        return 4
    log("流水线完成。")
    return 0


# ============================================================ v3: 逐表字段覆盖合并 / 跨表主键对齐

def _merged_fields_for_table(fields: dict, cfg: dict, tname: str) -> dict:
    """全局 fields + CONFIG['table_fields'][tname] 覆盖合并（convert_to/outliers/missing_types 深合并）。"""
    merged = {fn: (dict(fc) if isinstance(fc, dict) else fc) for fn, fc in fields.items()}
    ov = ((cfg.get("table_fields") or {}).get(tname, {}) or {})
    if isinstance(ov, dict):
        for fn, o in ov.items():
            if fn in merged and isinstance(merged[fn], dict) and isinstance(o, dict):
                m = dict(merged[fn])
                for k, v in o.items():
                    if k in ("convert_to", "outliers", "missing_types") and isinstance(v, dict) \
                            and isinstance(m.get(k), dict):
                        m[k] = {**m[k], **v}
                    else:
                        m[k] = v
                merged[fn] = m
            elif isinstance(o, dict):
                merged[fn] = dict(o)
    return merged


def _cross_table_value(row, fname, fc, canon_units):
    """从清洗表行中取出用于跨表比较的规范值（数值统一到 canonical unit；日期优先 ISO）。"""
    kind = fc.get("kind", "text")
    if kind == "number":
        target = canon_units.get(fname)
        target = canonical_unit(target) if target else None
        unit_here = canonical_unit(fc.get("unit", ""))
        base_col = None
        for cand in (f"{fname}__clean", f"{fname}__num"):
            if cand in row.index:
                base_col = cand
                break
        if base_col is None:
            return "", None
        raw = row.get(base_col, "")
        if raw is None or str(raw) == "":
            return "", None
        if target and unit_here and unit_here != target:
            conv_col = f"{fname}__{target}"
            if conv_col in row.index and str(row.get(conv_col, "")) != "":
                return str(row.get(conv_col)), None
            factor = unit_conversion_factor(unit_here, target)
            if factor is not None:
                try:
                    return fmt_dec(Decimal(str(raw)) * factor), None
                except Exception:
                    return str(raw), {"field": fname, "from_unit": unit_here, "to_unit": target,
                                      "method": "convert_failed"}
            return str(raw), {"field": fname, "from_unit": unit_here, "to_unit": target,
                              "method": "unsupported_factor", "note": "单位未统一，按原值比较"}
        return str(raw), None
    if kind == "date":
        iso_col = f"{fname}__iso"
        if iso_col in row.index and str(row.get(iso_col, "")) != "":
            return str(row.get(iso_col)), None
        return str(row.get(fname, "")), None
    return str(row.get(fname, "")), None


def _cross_table_align(out: Path, cfg: dict, fields: dict, table_names: list):
    """跨表主键对齐与一致性核对：输出 cross_table_report.json / cross_table_conflicts.csv / merged_master.csv。"""
    ccfg = cfg.get("cross_table")
    if not isinstance(ccfg, dict) or not ccfg or ccfg.get("enabled") is False:
        return None
    keys = ccfg.get("keys") or []
    if not keys or len(table_names) < 2:
        return None
    import pandas as pd

    remove_chars = ccfg.get("remove_chars", [" ", "-", "_"])
    key_flags = ccfg.get("key_norm", ["strip", "casefold", "fullwidth", "units"])
    canon_units = dict(ccfg.get("canonical_units") or {})
    field_map = ccfg.get("field_map") or {}
    priority_tables = [str(x) for x in (ccfg.get("priority_tables") or [])]

    frames, headers, key_maps, table_info = {}, {}, {}, {}
    for tname in table_names:
        fpath = out / f"cleaned_{tname}.csv"
        if not fpath.exists():
            continue
        df = pd.read_csv(fpath, dtype=str, keep_default_na=False)
        frames[tname] = df
        headers[tname] = set(df.columns)
        tmap = field_map.get(tname) or {}
        key_cols = [tmap.get(k, k) for k in keys]
        if any(c not in df.columns for c in key_cols):
            table_info[tname] = {"rows": len(df), "keys_found": False}
            key_maps[tname] = {}
            continue
        kmap = {}
        empty_key_rows = 0
        for idx, row in df.iterrows():
            nk = "|".join(normalize_key(row[c], key_flags, remove_chars) for c in key_cols)
            if not nk.replace("|", "").strip():
                empty_key_rows += 1
                continue
            ent = kmap.setdefault(nk, {"rows": 0, "values": {}, "row_ref": f"{tname}#row{idx + 2}"})
            ent["rows"] += 1
        key_maps[tname] = kmap
        table_info[tname] = {"rows": len(df), "keys_unique": len(kmap), "rows_with_empty_key": empty_key_rows,
                             "keys_found": True}

    compare_fields = ccfg.get("compare_fields")
    all_cfg_fields = set(fields)
    for t in table_names:
        all_cfg_fields |= set(_merged_fields_for_table(fields, cfg, t))
    if compare_fields is None:
        compare_fields = []
        for fname in sorted(all_cfg_fields):
            if fname in keys:
                continue
            if sum(1 for t in table_names if fname in headers.get(t, set())) >= 2:
                compare_fields.append(fname)

    unit_notes, seen_notes = [], set()
    for tname in table_names:
        if tname not in frames:
            continue
        df, kmap = frames[tname], key_maps.get(tname, {})
        if not kmap:
            continue
        tmap = field_map.get(tname) or {}
        key_cols = [tmap.get(k, k) for k in keys]
        tfields = _merged_fields_for_table(fields, cfg, tname)
        for idx, row in df.iterrows():
            nk = "|".join(normalize_key(row[c], key_flags, remove_chars) for c in key_cols)
            ent = kmap.get(nk)
            # 只对每组首行填值（近似重复已在单表内去重，正常应唯一）
            if ent is None or ent["values"]:
                continue
            vals = {}
            for fname in compare_fields:
                if fname not in df.columns:
                    continue
                fc = tfields.get(fname, {})
                val, note = _cross_table_value(row, fname, fc, canon_units)
                vals[fname] = val
                if note:
                    sig = (note.get("field"), note.get("from_unit"), note.get("to_unit"), note.get("method"))
                    if sig not in seen_notes:
                        seen_notes.add(sig)
                        unit_notes.append(note)
            ent["values"] = vals

    all_keys = sorted(set().union(*[set(m.keys()) for m in key_maps.values()])) if key_maps else []
    presence = {k: [t for t in table_names if k in key_maps.get(t, {})] for k in all_keys}
    comparisons = {f: {"match": 0, "mismatch": 0, "partial_missing": 0} for f in compare_fields}
    conflict_rows, merged_rows, merged_cols = [], [], []
    per_table_fields = [(t, f) for t in table_names for f in compare_fields if f in headers.get(t, set())]
    priority_resolutions = 0

    for k in all_keys:
        present = presence[k]
        row_out = {"key": k, "present_in": ";".join(present), "n_tables": len(present)}
        for fname in compare_fields:
            vals = {}
            for t in present:
                v = key_maps.get(t, {}).get(k, {}).get("values", {}).get(fname, "")
                if v is not None and str(v) != "":
                    vals[t] = str(v)
            distinct = sorted(set(vals.values()))
            chosen_table = None
            canonical_val = "|".join(distinct) if distinct else ""
            resolved = "yes"
            if len(present) < 2:
                status = "single_table"
            elif len(distinct) == 0:
                status = "no_value"
            elif len(distinct) == 1:
                if len(vals) < len(present):
                    status = "partial_missing"
                    comparisons[fname]["partial_missing"] += 1
                else:
                    status = "match"
                    comparisons[fname]["match"] += 1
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
                conflict_rows.append({
                    "key": k, "field": fname,
                    "values_json": json.dumps({t: key_maps[t][k]["values"].get(fname, "") for t in present},
                                              ensure_ascii=False, sort_keys=True),
                    "distinct_values_json": json.dumps(distinct, ensure_ascii=False),
                    "table_rows_json": json.dumps({t: key_maps[t][k]["row_ref"] for t in present},
                                                  ensure_ascii=False, sort_keys=True),
                    "status": "mismatch", "needs_review": resolved,
                    "priority_table": chosen_table or "",
                    "priority_value": canonical_val if chosen_table else "",
                    "basis": ccfg.get("basis", "cross_table alignment"),
                })
            row_out[f"{fname}__canonical"] = canonical_val
            row_out[f"{fname}__status"] = status
            if priority_tables:
                row_out[f"{fname}__resolved_by"] = chosen_table or ""
            for t in table_names:
                if (t, fname) in per_table_fields:
                    row_out[f"{t}.{fname}"] = key_maps.get(t, {}).get(k, {}).get("values", {}).get(fname, "")
        merged_rows.append(row_out)

    merged_cols = ["key", "present_in", "n_tables"]
    for fname in compare_fields:
        merged_cols += [f"{fname}__canonical", f"{fname}__status"]
        if priority_tables:
            merged_cols.append(f"{fname}__resolved_by")
    merged_cols += [f"{t}.{fname}" for t, fname in per_table_fields]

    report = {
        "skill_version": SKILL_VERSION,
        "enabled": True,
        "keys": keys,
        "key_norm": key_flags,
        "remove_chars": remove_chars,
        "tables": table_info,
        "keys_total_unique": len(all_keys),
        "keys_in_multiple_tables": sum(1 for k in all_keys if len(presence[k]) >= 2),
        "keys_single_table": sum(1 for k in all_keys if len(presence[k]) == 1),
        "fields_compared": compare_fields,
        "canonical_units": {f: canonical_unit(u) for f, u in canon_units.items()},
        "comparisons": comparisons,
        "conflicts_total": len(conflict_rows),
        "priority_tables": priority_tables,
        "priority_resolutions": priority_resolutions,
        "merged_rows": len(merged_rows),
        "unit_harmonization": unit_notes,
        "basis": ccfg.get("basis", ""),
    }
    (out / "cross_table_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    conflict_cols = ["key", "field", "values_json", "distinct_values_json", "table_rows_json",
                     "status", "needs_review", "basis"]
    if priority_tables:
        conflict_cols += ["priority_table", "priority_value"]
    _write_csv(out / "cross_table_conflicts.csv", conflict_cols, conflict_rows)
    _write_csv(out / "merged_master.csv", merged_cols, merged_rows)
    log(f"跨表对齐: keys={len(all_keys)} multi={report['keys_in_multiple_tables']} conflicts={len(conflict_rows)}")
    return report


# ============================================================ 指标清单 / 报告

def _build_quality_issues(metrics, fields, dropped, conflicts, outliers, changes) -> list:
    rows = []
    for tname, t in metrics["tables"].items():
        for field, fm in t["fields"].items():
            basis = fields.get(field, {}).get("basis", "")
            if "missing" in fm:
                m = fm["missing"]
                rows.append({"table": tname, "field": field, "issue_type": "missing_total",
                             "count": m["count"], "rate_pct": m["rate_pct"],
                             "action": "标注缺失类型，不填补", "basis": basis})
                for typ, cnt in (m.get("by_type") or {}).items():
                    rows.append({"table": tname, "field": field,
                                 "issue_type": f"missing:{typ}", "count": cnt,
                                 "rate_pct": m["rate_pct"], "action": "missing_mark", "basis": basis})
            if fm.get("parse_errors"):
                rows.append({"table": tname, "field": field, "issue_type": "parse_error",
                             "count": fm["parse_errors"], "rate_pct": "",
                             "action": "保留原值并 flag parse_error", "basis": basis})
            if "outliers" in fm and fm["outliers"]["flagged"]:
                rows.append({"table": tname, "field": field, "issue_type": "outlier_flagged",
                             "count": fm["outliers"]["flagged"], "rate_pct": "",
                             "action": f"outliers.csv 记录判据与决策", "basis": basis})
            if fm.get("conversions") and fm["conversions"].get("n"):
                c = fm["conversions"]
                rows.append({"table": tname, "field": field, "issue_type": "unit_converted",
                             "count": c["n"], "rate_pct": "",
                             "action": f"{c['from_unit']}->{c['to_unit']} factor={c['factor']} roundtrip_ok={c['roundtrip_ok']}",
                             "basis": basis})
            if fm.get("date") and fm["date"].get("parsed"):
                rows.append({"table": tname, "field": field, "issue_type": "date_normalized",
                             "count": fm["date"]["parsed"], "rate_pct": "",
                             "action": "ISO 化；原值保留", "basis": basis})
        rows.append({"table": tname, "field": "*", "issue_type": "duplicate_groups",
                     "count": t["duplicates"]["groups"], "rate_pct": "",
                     "action": "按主键规范化分组；保留规则见 rules.csv", "basis": ""})
    return rows


def _build_report(metrics, fields, failures, warnings, uncertainties) -> str:
    L = []
    L.append(f"# 数据质量报告 — {metrics['case_id']}\n")
    L.append(f"> Skill 版本: {SKILL_VERSION}。本报告全部数字由 run_cleaning.py 从清洗表计算生成；"
             "报告内嵌的机器可读指标块与 report_metrics.json 同源，并由 reconcile 重算核对。\n")
    s = metrics["summary"]
    L.append("## 1. 总览\n")
    L.append(f"- 输入行数: {s['rows_in']}")
    L.append(f"- 输出行数: {s['rows_out']}")
    L.append(f"- 缺失单元格: {s['missing_cells']}")
    L.append(f"- 解析失败: {s['parse_errors']}")
    L.append(f"- 异常标记: {s['outliers_flagged']}")
    L.append(f"- 去重移除行: {s['duplicates_dropped']}")
    L.append(f"- 组内冲突字段数: {s['conflicts']}")
    L.append(f"- 文本/编码修复单元格: {s.get('text_repairs', 0)}")
    L.append(f"- 跨表冲突字段数: {s.get('cross_table_conflicts', 0)}")
    L.append(f"- 单元格改动记录数: {s['cell_changes']}\n")
    for tname, t in metrics["tables"].items():
        L.append(f"## 表 {tname}\n")
        L.append(f"- 行数: 输入 {t['rows_in']} -> 输出 {t['rows_out']}；列数: 输入 {t['cols_in']} -> 输出 {t['cols_out']}")
        L.append(f"- 重复组: {t['duplicates']['groups']}；去重移除: {t['duplicates']['dropped_rows']}；"
                 f"冲突字段: {t['duplicates']['conflicts']}；异常标记: {t['outliers_total']}\n")
        L.append("### 字段级问题清单\n")
        L.append("| 字段 | 缺失条数 | 缺失率% | 缺失类型分布 | 解析失败 | 异常标记 | 换算 | 处理动作 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for field, fm in t["fields"].items():
            m = fm.get("missing", {})
            bt = ";".join(f"{k}:{v}" for k, v in (m.get("by_type") or {}).items()) or "-"
            o = fm.get("outliers", {})
            conv = fm.get("conversions")
            conv_s = f"{conv['from_unit']}->{conv['to_unit']} n={conv['n']} rt={conv['roundtrip_ok']}" if conv else "-"
            L.append(f"| {field} | {m.get('count', 0)} | {m.get('rate_pct', '0.00')} | {bt} | "
                     f"{fm.get('parse_errors', 0)} | {o.get('flagged', 0)} | {conv_s} | "
                     f"{fields.get(field, {}).get('note', '见 rules.csv')} |")
        L.append("\n### 描述性统计（仅清洗后非缺失记录；不推断总体）\n")
        L.append("| 字段 | n | 均值 | 中位数 | 最小 | 最大 | 合计 | 样本标准差 | 单位 |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for field, fm in t["fields"].items():
            st = fm.get("stats")
            if st:
                L.append(f"| {field} | {st['n_valid']} | {st['mean']} | {st['median']} | {st['min']} | "
                         f"{st['max']} | {st['sum']} | {st['std_sample']} | {st['unit']} |")
        L.append(f"\n统计假设: 基于清洗后非缺失有效记录；未做缺失填补；未对聚合表推断总体统计量。\n")
        L.append("### 图表\n")
        if t["charts"]:
            for ch in t["charts"]:
                L.append(f"- {ch['file']}: {ch['title']}（类型 {ch['type']}，数据来自 cleaned_{tname}.csv，行数 {ch['rows']}）")
        else:
            L.append("- 本案例未配置图表。")
        L.append("")
    ct = metrics.get("cross_table")
    if ct:
        L.append("## 跨表主键对齐\n")
        L.append(f"- 对齐键: {', '.join(ct.get('keys', []))}")
        L.append(f"- 唯一键总数: {ct.get('keys_total_unique')}；多表出现键: {ct.get('keys_in_multiple_tables')}；"
                 f"仅单表出现键: {ct.get('keys_single_table')}；合并主表行数: {ct.get('merged_rows')}")
        L.append(f"- 跨表冲突: {ct.get('conflicts_total')}（明细见 cross_table_conflicts.csv，合并表见 merged_master.csv）")
        for fname, c in (ct.get("comparisons") or {}).items():
            L.append(f"- 字段 {fname}: match={c.get('match', 0)} mismatch={c.get('mismatch', 0)} "
                     f"partial_missing={c.get('partial_missing', 0)}")
        if ct.get("unit_harmonization"):
            L.append(f"- 单位统一记录: {json.dumps(ct['unit_harmonization'], ensure_ascii=False)}")
        L.append("")
    L.append("## 失败、警告与不确定性\n")
    if failures:
        for f in failures:
            L.append(f"- [failure:{f.get('step')}] {f.get('field', '')} {f.get('row', '')}: {f.get('error')}")
    else:
        L.append("- 失败: 无")
    if warnings:
        for w in warnings:
            L.append(f"- [warning] {w}")
    if uncertainties:
        for u in uncertainties:
            L.append(f"- [uncertainty:{u.get('issue')}] {u.get('field', '')}: {u.get('detail', '')}")
    if not warnings and not uncertainties:
        L.append("- 警告/不确定性: 无")
    L.append("\n## 报告-表格一致性自检\n")
    L.append("- 脚本重读清洗表重算行数、逐字段缺失数、解析失败数、异常数、统计量并与本报告内嵌指标块比对，"
             "结果见 report_reconciliation.json。\n")
    L.append("<<<REPORT_METRICS_JSON>>>")
    L.append(json.dumps(metrics, ensure_ascii=False, sort_keys=True))
    L.append("<<<END_REPORT_METRICS_JSON>>>")
    return "\n".join(L) + "\n"


# ============================================================ 对账（真实重算）

def _extract_embedded_metrics(report_text: str):
    a_tag, b_tag = "<<<REPORT_METRICS_JSON>>>", "<<<END_REPORT_METRICS_JSON>>>"
    a = report_text.find(a_tag)
    b = report_text.find(b_tag)
    if a < 0 or b < 0 or b <= a:
        raise ValueError("报告缺少内嵌指标块")
    return json.loads(report_text[a + len(a_tag):b].strip())


def reconcile_outputs(out: Path, metrics: dict) -> dict:
    """重读清洗表/明细表重算关键指标，与 report_metrics.json 及报告内嵌指标逐项比对。"""
    import pandas as pd

    checks = []
    mismatches = []

    def add(metric: str, reported, recomputed):
        r_norm = _norm_val(reported)
        c_norm = _norm_val(recomputed)
        ok = (r_norm == c_norm)
        checks.append({"metric": metric, "reported": reported, "recomputed": recomputed,
                       "match": ok})
        if not ok:
            mismatches.append({"metric": metric, "reported": reported, "recomputed": recomputed})

    report_text = (out / "quality_report.md").read_text(encoding="utf-8")
    embedded = _extract_embedded_metrics(report_text)
    disk_metrics = json.loads((out / "report_metrics.json").read_text(encoding="utf-8"))
    add("embedded_equals_metrics_file", embedded == disk_metrics, True)

    dropped = pd.read_csv(out / "dropped.csv", dtype=str, na_filter=False, keep_default_na=False) \
        if (out / "dropped.csv").exists() else pd.DataFrame(columns=["table", "reason"])
    outliers = pd.read_csv(out / "outliers.csv", dtype=str, na_filter=False, keep_default_na=False) \
        if (out / "outliers.csv").exists() else pd.DataFrame(columns=["table", "field", "decision"])
    conflicts = pd.read_csv(out / "conflicts.csv", dtype=str, na_filter=False, keep_default_na=False) \
        if (out / "conflicts.csv").exists() else pd.DataFrame(columns=["table"])

    for tname, tm in disk_metrics["tables"].items():
        clean_path = out / f"cleaned_{tname}.csv"
        if not clean_path.exists():
            add(f"tables.{tname}.exists", True, False)
            continue
        df2 = pd.read_csv(clean_path, dtype=str, na_filter=False, keep_default_na=False)
        add(f"tables.{tname}.rows_out", tm["rows_out"], len(df2))
        d_dup = int(((dropped["table"] == tname) & (dropped["reason"] == "duplicate")).sum()) if len(dropped) else 0
        d_out = int(((dropped["table"] == tname) & (dropped["reason"].str.startswith("outlier"))).sum()) if len(dropped) else 0
        add(f"tables.{tname}.dropped_duplicates", tm["duplicates"]["dropped_rows"], d_dup)
        add(f"tables.{tname}.dropped_rows_total", tm["dropped_rows"], d_dup + d_out)
        add(f"tables.{tname}.conflicts", tm["duplicates"]["conflicts"],
            int((conflicts["table"] == tname).sum()) if len(conflicts) else 0)
        add(f"tables.{tname}.outliers_total", tm["outliers_total"],
            int((outliers["table"] == tname).sum()) if len(outliers) else 0)
        for field, fm in tm["fields"].items():
            mcol = f"{field}__missing_type"
            if mcol in df2.columns:
                recount = int((df2[mcol] != "").sum())
                add(f"tables.{tname}.{field}.missing_count", fm.get("missing", {}).get("count", 0), recount)
            pcol = f"{field}__parse_flag"
            if pcol in df2.columns:
                add(f"tables.{tname}.{field}.parse_errors", fm.get("parse_errors", 0),
                    int((df2[pcol] != "").sum()))
            st = fm.get("stats")
            if st and f"{field}__num" in df2.columns:
                use_col = f"{field}__clean" if f"{field}__clean" in df2.columns else f"{field}__num"
                vals = []
                for v in df2[use_col]:
                    if v == "":
                        continue
                    try:
                        vals.append(Decimal(v))
                    except InvalidOperation:
                        continue
                add(f"tables.{tname}.{field}.stats.n_valid", st["n_valid"], len(vals))
                if vals:
                    total = sum(vals, Decimal(0))
                    add(f"tables.{tname}.{field}.stats.sum", st["sum"], fmt_dec(total))
                    add(f"tables.{tname}.{field}.stats.min", st["min"], fmt_dec(min(vals)))
                    add(f"tables.{tname}.{field}.stats.max", st["max"], fmt_dec(max(vals)))
                    add(f"tables.{tname}.{field}.stats.mean", st["mean"], fmt_dec(round_stat(total / Decimal(len(vals)))))
                    add(f"tables.{tname}.{field}.stats.median", st["median"], fmt_dec(round_stat(median_dec(vals))))
    return {"skill_version": SKILL_VERSION, "all_match": len(mismatches) == 0,
            "n_checks": len(checks), "n_mismatch": len(mismatches),
            "mismatches": mismatches, "checks": checks}


def _norm_val(v):
    """对账比较用规范化：数值字符串按 Decimal 去尾零比较，其余按等值。"""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        try:
            return fmt_dec(Decimal(str(v)))
        except InvalidOperation:
            return str(v)
    s = str(v).strip()
    try:
        return fmt_dec(Decimal(s))
    except InvalidOperation:
        return s


# ============================================================ 图表

def _make_charts(df, charts_cfg, charts_dir: Path, name: str):
    infos = []
    if not charts_cfg:
        return infos
    try:
        import pandas as pd
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        log(f"matplotlib 不可用，跳过图表: {exc}")
        return infos
    try:
        plt.rcParams["axes.unicode_minus"] = False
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
    for idx, ch in enumerate(charts_cfg):
        ctype = ch.get("type")
        x, y = ch.get("x"), ch.get("y")
        try:
            if len(df) == 0:
                log(f"图表 {ch.get('out')} 跳过: 清洗表为空")
                continue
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
            out_name = ch.get("out", f"chart_{idx+1}.png")
            fig.savefig(charts_dir / out_name, metadata={"Software": "scientific-data-cleaning"})
            plt.close(fig)
            infos.append({"file": f"charts/{out_name}", "type": ctype,
                          "title": ch.get("title", ctype), "rows": int(len(df))})
            log(f"图表已写: {charts_dir / out_name}")
        except Exception as exc:
            log(f"图表失败 {ch}: {exc}")
    return infos


# ============================================================ v3: output_contract 自动读取/填充

def _contract_keys(contract) -> list:
    if isinstance(contract, dict):
        return [str(k) for k in contract.keys()]
    if isinstance(contract, list):
        keys = []
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for k in ("name", "field", "key", "id"):
                    if isinstance(item.get(k), str):
                        keys.append(item[k])
                        break
        return keys
    return []


def _contract_hint(contract, key) -> str:
    if isinstance(contract, dict):
        v = contract.get(key)
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            return " ".join(str(x) for x in v.values() if isinstance(x, str))
    return ""


def _guess_contract_value(key, hint, out, result, skill_version):
    """按字段名+契约描述关键词，把已产出的结果映射到 output_contract 字段。"""
    kl = f"{key} {hint}".lower()

    def has(*ws):
        return any(w in kl for w in ws)

    arts = result.get("artifacts", {})
    summary = result.get("summary", {})
    cleaned = arts.get("cleaned_table", [])
    if key in result:
        return result[key]
    if key in summary:
        return summary[key]
    # 契约字段名/描述直接点名已存在的输出文件时优先返回该文件
    if (out / key).is_file():
        return key
    for fn in re.findall(r"[\w.\-\u4e00-\u9fff]+(?:/[\w.\-\u4e00-\u9fff]+)*\.(?:csv|tsv|json|md|txt|xlsx)",
                         str(hint or ""), re.I):
        fn = fn.lstrip("/")
        if (out / fn).is_file():
            return fn
    if has("workorder", "工单"):
        if has("spec", "文件", "file", "path"):
            if (out / "workorder_spec.json").exists():
                return "workorder_spec.json"
        if (out / "workorder_spec.json").exists():
            try:
                wo = json.loads((out / "workorder_spec.json").read_text(encoding="utf-8"))
                if has("file", "files", "文件", "产物"):
                    return [s.get("file") for s in wo.get("satisfied", [])]
                return {"requested": wo.get("requested", []),
                        "satisfied": [s.get("file") for s in wo.get("satisfied", [])],
                        "unresolved": [u.get("file") for u in wo.get("unresolved", [])]}
            except Exception:
                pass
    if has("case_id", "case id", "案例编号"):
        return result.get("case_id")
    if has("status", "状态") and not has("report", "报告"):
        return result.get("status")
    if has("cleaned_table", "cleaned table", "clean_table", "cleaned csv", "清洗表", "清洗后表"):
        if has("list", "files", "paths", "tables", "列表") or len(cleaned) != 1:
            return cleaned
        return cleaned[0] if cleaned else None
    if has("cross_table", "cross table", "跨表"):
        if has("conflict", "冲突"):
            return "cross_table_conflicts.csv"
        if has("merged", "合并", "master"):
            return "merged_master.csv"
        return "cross_table_report.json"
    if has("quality_report", "quality report", "质量报告"):
        return "quality_report.md"
    if has("quality_issues", "quality issues", "质量问题"):
        return "quality_issues.csv"
    if has("reconciliation", "对账"):
        return "report_reconciliation.json"
    if has("evidence_manifest", "evidence manifest", "证据清单"):
        return "evidence_manifest.json"
    if has("run_manifest", "run manifest"):
        return "run_manifest.json"
    if has("report_metrics", "report metrics", "指标"):
        if has("file", "path", "json"):
            return "report_metrics.json"
        return summary
    if has("change_log", "change log", "change record", "变更", "修改记录"):
        return "change_log.csv"
    if has("outlier", "异常值"):
        return "outliers.csv"
    if has("conflict", "冲突"):
        return "conflicts.csv"
    if has("dropped", "剔除记录", "删除记录"):
        return "dropped.csv"
    if has("rules", "规则表"):
        return "rules.csv"
    if has("chart", "figure", "图表"):
        return arts.get("charts", [])
    if has("sources", "input files", "输入文件", "来源文件") and has("list", "files", "列表"):
        return result.get("sources")
    if has("uncertaint", "不确定性"):
        return result.get("uncertainty")
    if has("failure", "error", "失败", "错误"):
        return result.get("failures")
    if has("artifact", "artifacts", "output files", "产物"):
        return arts
    if has("report", "报告"):
        return "quality_report.md"
    if has("metric", "summary", "统计", "汇总"):
        for k, v in summary.items():
            if k.lower() in kl:
                return v
        return summary
    if has("skill_version", "version", "版本"):
        return skill_version
    for k, v in summary.items():
        if k.lower() in key.lower():
            return v
    return None


def _pick_case_id(cj: dict, default):
    """从 case.json 中稳健提取 case_id（兼容 case_id/caseId/id/name）。"""
    if isinstance(cj, dict):
        for k in ("case_id", "caseId", "caseID", "id", "name"):
            v = cj.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v).strip()
    return default


def _pick_contract(cj: dict):
    """从 case.json 中稳健提取输出契约（output_contract / 含 contract 的键 / required_outputs / outputs）。"""
    if not isinstance(cj, dict):
        return None
    if cj.get("output_contract") is not None:
        return cj.get("output_contract")
    for k, v in cj.items():
        if "contract" in str(k).lower() and isinstance(v, (dict, list)):
            return v
    for k in ("required_outputs", "requiredOutputs", "required_output_fields", "outputs", "output_fields"):
        v = cj.get(k)
        if isinstance(v, (dict, list)):
            return v
    return None


def _apply_output_contract(out: Path, case_json_path, case_dir=None):
    """读取 case.json 的 output_contract，逐字段核对并在缺失时按语义映射自动填充 result.json。"""
    if not case_json_path:
        return None
    p = Path(case_json_path)
    if not p.is_absolute() and case_dir is not None:
        p = Path(case_dir) / p
    result_path = out / "result.json"
    if not result_path.exists():
        return None
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if not p.exists():
        check = {"source": str(case_json_path), "found": False, "required": [], "present": [],
                 "auto_filled": [], "unresolved": [], "note": "case.json 不存在，未核对 output_contract"}
        (out / "output_contract_check.json").write_text(
            json.dumps(check, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return check
    try:
        cj = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        check = {"source": str(case_json_path), "found": True, "required": [], "present": [], "auto_filled": [],
                 "unresolved": [], "note": f"case.json 解析失败: {exc}"}
        (out / "output_contract_check.json").write_text(
            json.dumps(check, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return check
    if result.get("case_id") in (None, "", "unknown") and isinstance(cj, dict):
        result["case_id"] = _pick_case_id(cj, result.get("case_id"))
    contract = _pick_contract(cj)
    keys = _contract_keys(contract) if contract is not None else []
    template = {}
    if case_dir is not None:
        for cand in (Path(case_dir) / "result.json", Path(case_dir) / "templates" / "result.json"):
            if cand.exists():
                try:
                    template = json.loads(cand.read_text(encoding="utf-8-sig"))
                    break
                except Exception:
                    pass
    present, auto_filled, unresolved = [], [], []
    for k in keys:
        if k in result:
            present.append(k)
            continue
        guess = _guess_contract_value(k, _contract_hint(contract, k), out, result, SKILL_VERSION)
        if guess is not None:
            result[k] = guess
            auto_filled.append(k)
        elif k in template:
            result[k] = template[k]
            auto_filled.append(k)
        else:
            result[k] = None
            unresolved.append(k)
    check = {"source": str(case_json_path), "found": True, "required": keys, "present": present,
             "auto_filled": auto_filled, "unresolved": unresolved}
    if contract is None:
        check["note"] = "case.json 中未发现 output_contract 字段"
    result["output_contract"] = check
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    (out / "output_contract_check.json").write_text(
        json.dumps(check, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    log(f"output_contract: required={len(keys)} present={len(present)} "
        f"auto_filled={len(auto_filled)} unresolved={len(unresolved)}")
    return check


# ============================================================ 写出工具

def _write_csv(path: Path, header, rows):
    norm_rows = []
    for r in rows:
        norm_rows.append({k: ("" if r.get(k) is None else r.get(k)) for k in header})
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in norm_rows:
            w.writerow(r)


def _update_result_json_workorder(out: Path):
    """把 workorder_spec.json 摘要写入 result.json（保持确定性排序）。"""
    result_path, spec_path = out / "result.json", out / "workorder_spec.json"
    if not result_path.exists() or not spec_path.exists():
        return
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
        wo = json.loads(spec_path.read_text(encoding="utf-8"))
        result.setdefault("artifacts", {})["workorder"] = {
            "spec": "workorder_spec.json",
            "files": [s.get("file") for s in wo.get("satisfied", [])],
        }
        result["workorder"] = {
            "requested": wo.get("requested", []),
            "satisfied": [s.get("file") for s in wo.get("satisfied", [])],
            "already_present": [a.get("file") for a in wo.get("already_present", [])],
            "unresolved": [u.get("file") for u in wo.get("unresolved", [])],
        }
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
                               encoding="utf-8")
    except Exception:
        pass


def _write_result_json(out: Path, case_id, failures, uncertainties, summary, input_info, change_log, metrics):
    result = {
        "case_id": case_id,
        "skill_version": SKILL_VERSION,
        "status": "partial" if failures else "success",
        "summary": summary,
        "artifacts": {
            "cleaned_table": sorted(p.name for p in out.glob("cleaned_*.csv")),
            "rules": "rules.csv",
            "change_log": "change_log.csv",
            "dropped": "dropped.csv",
            "outliers": "outliers.csv",
            "conflicts": "conflicts.csv",
            "quality_issues": "quality_issues.csv",
            "quality_report": "quality_report.md",
            "report_metrics": "report_metrics.json",
            "reconciliation": "report_reconciliation.json",
            "evidence_manifest": "evidence_manifest.json",
            "run_manifest": "run_manifest.json",
            "run_log": "run_log.txt",
            "charts": sorted(f"charts/{p.name}" for p in (out / "charts").glob("*.png")),
        },
        "sources": [{"name": i["name"], "sha256": i["sha256"], "bytes": i["bytes"]} for i in input_info],
        "uncertainty": uncertainties,
        "change_records": {"count": len(change_log), "detail_file": "change_log.csv"},
        "failures": failures,
    }
    if (out / "cross_table_report.json").exists():
        result["artifacts"]["cross_table"] = {
            "report": "cross_table_report.json",
            "conflicts": "cross_table_conflicts.csv",
            "merged_master": "merged_master.csv",
        }
    if "cross_table" in metrics:
        ct = metrics["cross_table"]
        result["cross_table"] = {
            "keys_total_unique": ct.get("keys_total_unique"),
            "keys_in_multiple_tables": ct.get("keys_in_multiple_tables"),
            "conflicts_total": ct.get("conflicts_total"),
            "report": "cross_table_report.json",
        }
    if (out / "workorder_spec.json").exists():
        try:
            wo = json.loads((out / "workorder_spec.json").read_text(encoding="utf-8"))
            result["artifacts"]["workorder"] = {
                "spec": "workorder_spec.json",
                "files": [s.get("file") for s in wo.get("satisfied", [])],
            }
            result["workorder"] = {
                "requested": wo.get("requested", []),
                "satisfied": [s.get("file") for s in wo.get("satisfied", [])],
                "already_present": [a.get("file") for a in wo.get("already_present", [])],
                "unresolved": [u.get("file") for u in wo.get("unresolved", [])],
            }
        except Exception:
            pass
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
                                     encoding="utf-8")


def _deterministic_files(out: Path):
    files = []
    for p in sorted(out.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(out).as_posix()
        if rel in ("run_manifest.json", "run_log.txt"):
            continue
        if rel.startswith("out.backup"):
            continue
        files.append(rel)
    return files


def _write_evidence_manifest(out: Path, case_id, input_info):
    arts = []
    for rel in _deterministic_files(out):
        p = out / rel
        if rel == "evidence_manifest.json":
            continue
        arts.append({"path": rel, "sha256": sha256(p), "bytes": p.stat().st_size})
    manifest = {
        "skill_version": SKILL_VERSION,
        "case_id": case_id,
        "inputs": [{"name": i["name"], "sha256": i["sha256"], "bytes": i["bytes"]} for i in input_info],
        "artifacts": arts,
    }
    (out / "evidence_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def _write_run_manifest(out: Path, cfg, workorder, failures, seed, t0, warnings):
    import platform
    versions = {"python": sys.version.split()[0], "platform": platform.platform()}
    try:
        import pandas as pd
        versions["pandas"] = pd.__version__
    except Exception:
        pass
    try:
        import numpy as np
        versions["numpy"] = np.__version__
    except Exception:
        pass
    try:
        import matplotlib
        versions["matplotlib"] = matplotlib.__version__
    except Exception:
        pass
    det = {}
    for rel in _deterministic_files(out):
        det[rel] = sha256(out / rel)
    manifest = {
        "skill_version": SKILL_VERSION,
        "case_id": cfg.get("case_id"),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_seconds": round(time.time() - t0, 3),
        "command": sys.argv,
        "seed": seed,
        "versions": versions,
        "workorder": [{"step": w.get("step"), "action": w.get("action"), "basis": w.get("basis", "")}
                      for w in workorder],
        "config_warnings": warnings,
        "failures": failures,
        "deterministic_artifacts_sha256": det,
    }
    (out / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
    lines = ["# run_log", f"skill_version={SKILL_VERSION}",
             f"case_id={cfg.get('case_id')}", f"started={datetime.now().isoformat()}",
             "## workorder"]
    for w in workorder:
        lines.append(f"- step {w.get('step')}: {w.get('action')} (basis: {w.get('basis', '')})")
    lines.append("## session log")
    lines.extend(LOG_LINES)
    if failures:
        lines.append("## failures")
        lines.extend(json.dumps(f, ensure_ascii=False) for f in failures)
    (out / "run_log.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_empty_outputs(out: Path, case_id, failures, warnings):
    metrics = {"skill_version": SKILL_VERSION, "case_id": case_id, "tables": {},
               "summary": {"rows_in": 0, "rows_out": 0, "missing_cells": 0, "parse_errors": 0,
                           "outliers_flagged": 0, "duplicates_dropped": 0, "conflicts": 0,
                           "cell_changes": 0}}
    report = (f"# 数据质量报告 — {case_id}\n\n无可用输入表。失败明细: "
              f"{json.dumps(failures, ensure_ascii=False)}；警告: {json.dumps(warnings, ensure_ascii=False)}\n"
              "本报告数字与（空的）清洗结果一致。\n\n<<<REPORT_METRICS_JSON>>>\n"
              + json.dumps(metrics, ensure_ascii=False, sort_keys=True)
              + "\n<<<END_REPORT_METRICS_JSON>>>\n")
    (out / "quality_report.md").write_text(report, encoding="utf-8")
    (out / "report_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2, sort_keys=True),
                                             encoding="utf-8")
    recon = {"skill_version": SKILL_VERSION, "all_match": True, "n_checks": 0,
             "n_mismatch": 0, "mismatches": [], "checks": []}
    (out / "report_reconciliation.json").write_text(json.dumps(recon, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
    for fn, header in [("rules.csv", ["table", "rule_id", "field", "action", "params", "basis", "affected_rows"]),
                       ("change_log.csv", ["row_id", "table", "field", "raw_value", "new_value", "action", "rule_id", "basis"]),
                       ("dropped.csv", ["row_id", "table", "group_key", "duplicate_of", "reason", "keep_rule", "basis"]),
                       ("outliers.csv", ["table", "row_id", "field", "raw_value", "numeric_value", "methods", "criterion", "decision", "rationale", "basis"]),
                       ("conflicts.csv", ["table", "group_key", "field", "values_json", "distinct_values_json", "kept_row", "kept_value", "decision", "needs_review", "basis"]),
                       ("quality_issues.csv", ["table", "field", "issue_type", "count", "rate_pct", "action", "basis"])]:
        _write_csv(out / fn, header, [])
    _write_result_json(out, case_id, failures, [], metrics["summary"], [], [], metrics)
    _write_evidence_manifest(out, case_id, [])
    _write_run_manifest(out, {"case_id": case_id}, [], failures, 0, time.time(), warnings)


# ============================================================ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="配置驱动的科研数据清洗流水线 (Skill v3.2.0)")
    ap.add_argument("config", nargs="?", help="定义 CONFIG 的 .py 文件")
    ap.add_argument("--auto", metavar="CASE_DIR", default=None,
                    help="一键模式：扫描 case 目录（case.json/字典/工单/数据表），自动推断配置并运行")
    ap.add_argument("--workdir", default=None, help="工作目录（默认 config 所在目录；--auto 时默认 CASE_DIR/_auto_work）")
    ap.add_argument("--out", default=None, help="最终输出目录（默认 <workdir>/out）")
    ap.add_argument("--strict", action="store_true", help="对账不一致时返回退出码 4")
    args = ap.parse_args(argv)

    if args.auto:
        case_dir = Path(args.auto).resolve()
        if not case_dir.is_dir():
            log(f"CASE_DIR 不存在: {case_dir}")
            return 2
        workdir = Path(args.workdir).resolve() if args.workdir else case_dir / "_auto_work"
        workdir.mkdir(parents=True, exist_ok=True)
        try:
            import pandas  # noqa: F401
        except Exception:
            log("pandas 不可用，回退到 minimal_run.py（纯标准库，仅 CSV/TSV）")
            import subprocess
            cmd = [sys.executable, str(Path(__file__).with_name("minimal_run.py")),
                   "--auto", str(case_dir), "--workdir", str(workdir)]
            if args.out:
                cmd += ["--out", args.out]
            if args.strict:
                cmd += ["--strict"]
            return subprocess.call(cmd)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import suggest_config
        try:
            cfg = suggest_config.suggest_from_case_dir(case_dir)
            if not cfg.get("inputs"):
                raise ValueError("未在 case 目录发现可用数据表")
            cfg["_base_dir"] = str(case_dir)
            cfg_path = workdir / "auto_config.json"
            cfg_path.write_text(
                json.dumps({k: v for k, v in cfg.items() if k != "_base_dir"},
                           ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
            log(f"--auto 配置已生成: {cfg_path}")
        except Exception as exc:
            log(f"--auto 配置推断失败: {exc}")
            return 3
        try:
            return run(cfg, workdir, strict=args.strict, out_dir=args.out)
        except Exception:
            log("未捕获异常:\n" + traceback.format_exc())
            return 1

    if not args.config:
        ap.error("需要提供 config 文件，或使用 --auto CASE_DIR")
    config_path = Path(args.config).resolve()
    workdir = Path(args.workdir).resolve() if args.workdir else config_path.parent
    workdir.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(config_path.parent))
    try:
        ns = {}
        exec(compile(config_path.read_text(encoding="utf-8-sig"), str(config_path), "exec"), ns)
        cfg = ns.get("CONFIG")
        if not isinstance(cfg, dict):
            raise ValueError("config 中未找到 CONFIG 字典")
        cfg["_base_dir"] = str(config_path.parent)
    except Exception as exc:
        log(f"读取配置失败: {exc}")
        return 3

    try:
        return run(cfg, workdir, strict=args.strict, out_dir=args.out)
    except Exception:
        log("未捕获异常:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
