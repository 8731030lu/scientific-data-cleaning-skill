#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""units.py — 单位写法别名归一化与常用量纲换算因子（标准库，无第三方依赖）。"""
import re
import unicodedata
from decimal import Decimal

CANONICAL_UNITS = [
    "mg/L", "μg/mL", "g/L", "ng/mL", "μg/L", "ng/L", "mg/mL", "mg/kg", "μg/kg",
    "%", "°C", "ppm", "ppb", "nm", "μm", "mm", "cm", "m", "mL", "μL", "L", "mg", "μg",
    "g", "kg", "mM", "μM", "mol/L", "mmol/L", "μmol/L",
    "CFU/mL", "CFU/L", "copies/mL", "copies/L", "IU/mL", "IU/L",
    "mL/min", "L/min", "μL/min", "s", "min", "h",
]

# 质量浓度统一到 mg/L 的倍率（保持向后兼容；跨表单位统一/换算因子使用）
UNIT_SCALE = {
    "g/L": "1000", "mg/L": "1", "μg/mL": "1", "mg/mL": "1000",
    "ng/mL": "0.001", "μg/L": "0.001", "ng/L": "0.000001",
}

# 可互换量纲（每个量纲内部以统一基准单位的倍率表示）；不同量纲之间拒绝换算
UNIT_DIMENSIONS = {
    "mass_concentration": UNIT_SCALE,
    "molar_concentration": {
        "mol/L": "1", "mmol/L": "0.001", "mM": "0.001",
        "μmol/L": "0.000001", "μM": "0.000001",
    },
    "mass": {"kg": "1000", "g": "1", "mg": "0.001", "μg": "0.000001"},
    "volume": {"L": "1", "mL": "0.001", "μL": "0.000001"},
    "length": {"m": "1", "cm": "0.01", "mm": "0.001", "μm": "0.000001", "nm": "0.000000001"},
    "mass_fraction": {
        "%": "0.01", "ppm": "0.000001", "ppb": "0.000000001",
        "mg/kg": "0.000001", "μg/kg": "0.000000001",
    },
    "time": {"h": "3600", "min": "60", "s": "1"},
    "flow_rate": {"L/min": "1", "mL/min": "0.001", "μL/min": "0.000001"},
    "cfu_concentration": {"CFU/mL": "1", "CFU/L": "0.001"},
    "copies_concentration": {"copies/mL": "1", "copies/L": "0.001"},
    "iu_concentration": {"IU/mL": "1", "IU/L": "0.001"},
}
_UNIT_DIM = {}
for _dim, _tab in UNIT_DIMENSIONS.items():
    for _u, _fac in _tab.items():
        _UNIT_DIM.setdefault(_u, (_dim, Decimal(_fac)))


def _unit_key(u) -> str:
    """单位写法归一化键：大小写/微符号/中点/上标/空格/每单位写法差异。"""
    raw = unicodedata.normalize("NFKC", str(u or "")).strip()
    # 摩尔浓度 M（mM/μM）与长度 mm 区分：先保护大写 M，再小写化
    raw = re.sub(r"M(?![A-Za-z])", "§M§", raw)
    s = raw.lower().replace("§", "@")
    s = s.replace("µ", "μ").replace("μ", "u")
    for ch in ["·", "•", "*", "⋅", "∙", "・", ".", "^", "_"]:
        s = s.replace(ch, "")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*ml\s*[-−–—]?\s*1$", "/ml", s)
    s = re.sub(r"(?<!o)l\s*[-−–—]?\s*1$", "/l", s)
    s = re.sub(r"([a-zμ]+)\s*[-−–—]\s*1$", r"/\1", s)
    s = s.replace(" ", "")
    return s


UNIT_CANON_BY_KEY = {_unit_key(u): u for u in CANONICAL_UNITS}
UNIT_PHRASE_RE = re.compile(
    r"(?i)(?:mg|μg|ug|µg|ng|g|mmol|μmol|umol|mol)\s*(?:/\s*|[·•⋅・]\s*|\s+)(?:ml|mL|l|L)"
    r"(?:\s*(?:-|−|–|—|\^)?\s*1)?\b")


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
    """返回 from→to 的 Decimal 换算因子；量纲不同或不支持则返回 None。"""
    fu, tu = canonical_unit(from_unit), canonical_unit(to_unit)
    if fu == tu:
        return Decimal(1)
    if fu in UNIT_SCALE and tu in UNIT_SCALE:
        return Decimal(UNIT_SCALE[fu]) / Decimal(UNIT_SCALE[tu])
    if fu in _UNIT_DIM and tu in _UNIT_DIM:
        dim_f, fac_f = _UNIT_DIM[fu]
        dim_t, fac_t = _UNIT_DIM[tu]
        if dim_f == dim_t:
            return fac_f / fac_t
    return None
