#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""units.py — 单位写法别名归一化与常用换算因子（标准库，无第三方依赖）。"""
import re
import unicodedata
from decimal import Decimal

CANONICAL_UNITS = [
    "mg/L", "μg/mL", "g/L", "ng/mL", "μg/L", "ng/L", "mg/mL", "mg/kg", "μg/kg",
    "%", "°C", "ppm", "ppb", "nm", "μm", "mm", "cm", "mL", "μL", "L", "mg", "μg",
    "g", "kg", "mM", "μM", "mol/L", "mmol/L", "μmol/L",
]

# 质量浓度统一到 mg/L 的倍率（用于跨表单位统一/换算因子）
UNIT_SCALE = {
    "g/L": "1000", "mg/L": "1", "μg/mL": "1", "mg/mL": "1000",
    "ng/mL": "0.001", "μg/L": "0.001", "ng/L": "0.000001",
}


def _unit_key(u) -> str:
    """单位写法归一化键：大小写/微符号/中点/上标/空格/每单位写法差异。"""
    s = unicodedata.normalize("NFKC", str(u or "")).strip().lower()
    s = s.replace("µ", "μ").replace("μ", "u")
    for ch in ["·", "•", "*", "⋅", "∙", "・", ".", "^", "_"]:
        s = s.replace(ch, "")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*ml\s*[-−–—]?\s*1$", "/ml", s)
    s = re.sub(r"l\s*[-−–—]?\s*1$", "/l", s)
    s = s.replace(" ", "")
    return s


UNIT_CANON_BY_KEY = {_unit_key(u): u for u in CANONICAL_UNITS}
UNIT_PHRASE_RE = re.compile(
    r"(?i)(?:mg|μg|ug|µg|ng|g)\s*(?:/\s*|[·•⋅・]\s*|\s+)(?:ml|mL|l|L)(?:\s*(?:-|−|–|—|\^)?\s*1)?\b")


def canonical_unit(u):
    """把单位写法（如 'ug/mL'、'mg l-1'、'mg·L⁻¹'）归一到规范写法；未知则原样返回。"""
    if u is None:
        return u
    s = str(u).strip()
    return UNIT_CANON_BY_KEY.get(_unit_key(s), s)


def canonicalize_units_in_text(s: str) -> str:
    """把文本中的单位短语统一为规范写法（用于主键规范化 flag='units'）。"""
    if not s:
        return s
    t = unicodedata.normalize("NFKC", s)

    def _repl(m):
        return canonical_unit(m.group(0))

    return UNIT_PHRASE_RE.sub(_repl, t)


def unit_conversion_factor(from_unit, to_unit):
    """返回 from→to 的 Decimal 换算因子；不支持则返回 None。"""
    fu, tu = canonical_unit(from_unit), canonical_unit(to_unit)
    if fu == tu:
        return Decimal(1)
    if fu in UNIT_SCALE and tu in UNIT_SCALE:
        return Decimal(UNIT_SCALE[fu]) / Decimal(UNIT_SCALE[tu])
    return None
