# -*- coding: utf-8 -*-
"""config_example.py — 合成示例配置（仅示意接口，不是任何正式案例的答案）。

正式案例使用时：依据 /input 中的数据字典与清洗工单逐字段改写本文件，
不得沿用示例中的任何字段语义、单位、QC 边界或主键。
"""

CONFIG = {
    "case_id": "example-synthetic",
    "seed": 0,
    "inputs": [
        {"path": "synthetic_dirty.csv", "kind": "csv", "encoding": "auto", "sep": "auto",
         "name": "synthetic_dirty"},
    ],
    # 全局缺失码（字段级可在 fields.<f>.missing_codes 中追加/覆盖）
    "missing_codes": ["", "-999", "NA", "N/A", "null", "<LOD", "ＮＡ"],
    "fields": {
        "sample_id": {"kind": "id", "id_field": True,
                      "basis": "示例字典 §2: 样品编号，主键"},
        "conc_mgL": {"kind": "number", "unit": "mg/L",
                     "qc_min": 0, "qc_max": 100,
                     "convert_to": {"unit": "μg/mL", "factor": "1"},
                     "missing_types": {"-999": "录入缺失", "<LOD": "低于检出限",
                                       "ＮＡ": "录入缺失", "NA": "录入缺失"},
                     "lod_policy": {"mode": "keep"},
                     "outliers": {"methods": ["bounds", "iqr", "mad"],
                                  "iqr_k": "1.5", "mad_threshold": "3.5",
                                  "decision": "flag",
                                  "basis": "示例工单 §5: 默认只标记，不删除不盖帽"},
                     "basis": "示例字典 §3: 浓度，物理范围 0-100 mg/L；示例工单 §3 要求换算为 μg/mL"},
        "measured_date": {"kind": "date",
                          "basis": "示例字典 §4: 采样日期"},
        "note": {"kind": "text", "basis": "示例字典 §5: 备注"},
    },
    "dedupe": {"keys": ["sample_id"],
               "key_norm": ["strip", "casefold", "fullwidth"],
               "remove_chars": [" ", "-", "_"],
               "keep": "first",
               "basis": "示例字典 §2: 样品编号唯一；示例工单 §4 近似重复处理（keep=first 保留先出现的规范记录）"},
    "charts": [
        {"type": "bar", "x": "sample_id", "y": "conc_mgL__num",
         "out": "conc_by_sample.png", "title": "浓度按样品（示例）"},
    ],
    "workorder": [
        {"step": 1, "action": "encoding_check", "basis": "示例工单 §1"},
        {"step": 2, "action": "missing_mark", "basis": "示例工单 §2"},
        {"step": 3, "action": "numeric_parse_unit_convert", "basis": "示例工单 §3"},
        {"step": 4, "action": "deduplicate", "basis": "示例工单 §4"},
        {"step": 5, "action": "outlier_qc", "basis": "示例工单 §5"},
        {"step": 6, "action": "quality_report_reconcile", "basis": "示例工单 §6"},
    ],
}
