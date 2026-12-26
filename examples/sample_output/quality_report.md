# 数据质量报告 — example-synthetic

> Skill 版本: 3.2.1。本报告全部数字由 run_cleaning.py 从清洗表计算生成；报告内嵌的机器可读指标块与 report_metrics.json 同源，并由 reconcile 重算核对。

## 1. 总览

- 输入行数: 8
- 输出行数: 7
- 缺失单元格: 4
- 解析失败: 0
- 异常标记: 2
- 去重移除行: 1
- 组内冲突字段数: 1
- 文本/编码修复单元格: 1
- 跨表冲突字段数: 0
- 单元格改动记录数: 18

## 表 synthetic_dirty

- 行数: 输入 8 -> 输出 7；列数: 输入 4 -> 输出 20
- 重复组: 1；去重移除: 1；冲突字段: 1；异常标记: 2

### 字段级问题清单

| 字段 | 缺失条数 | 缺失率% | 缺失类型分布 | 解析失败 | 异常标记 | 换算 | 处理动作 |
|---|---|---|---|---|---|---|---|
| sample_id | 0 | 0.00 | - | 0 | 0 | - | 见 rules.csv |
| conc_mgL | 3 | 42.86 | 低于检出限:1;录入缺失:2 | 0 | 2 | mg/L->μg/mL n=5 rt=True | 见 rules.csv |
| measured_date | 0 | 0.00 | - | 0 | 0 | - | 见 rules.csv |
| note | 1 | 14.29 | 录入缺失:1 | 0 | 0 | - | 见 rules.csv |

### 描述性统计（仅清洗后非缺失记录；不推断总体）

| 字段 | n | 均值 | 中位数 | 最小 | 最大 | 合计 | 样本标准差 | 单位 |
|---|---|---|---|---|---|---|---|---|
| conc_mgL | 4 | 340.625 | 81.25 | 0 | 1200 | 1362.5 | 576.932892544705 | mg/L |

统计假设: 基于清洗后非缺失有效记录；未做缺失填补；未对聚合表推断总体统计量。

### 图表

- charts/conc_by_sample.png: 浓度按样品（示例）（类型 bar，数据来自 cleaned_synthetic_dirty.csv，行数 7）

## 失败、警告与不确定性

- 失败: 无
- 警告/不确定性: 无

## 报告-表格一致性自检

- 脚本重读清洗表重算行数、逐字段缺失数、解析失败数、异常数、统计量并与本报告内嵌指标块比对，结果见 report_reconciliation.json。

<<<REPORT_METRICS_JSON>>>
{"case_id": "example-synthetic", "skill_version": "3.2.1", "summary": {"cell_changes": 18, "conflicts": 1, "cross_table_conflicts": 0, "duplicates_dropped": 1, "missing_cells": 4, "outliers_flagged": 2, "parse_errors": 0, "rows_in": 8, "rows_out": 7, "text_repairs": 1}, "tables": {"synthetic_dirty": {"charts": [{"file": "charts/conc_by_sample.png", "rows": 7, "title": "浓度按样品（示例）", "type": "bar"}], "cols_in": 4, "cols_out": 20, "dropped_rows": 1, "duplicates": {"conflicts": 1, "dropped_rows": 1, "groups": 1}, "fields": {"conc_mgL": {"conversions": {"factor": "1", "from_unit": "mg/L", "n": 5, "roundtrip_ok": true, "to_unit": "μg/mL"}, "missing": {"by_type": {"低于检出限": 1, "录入缺失": 2}, "count": 3, "lod_values": [], "rate_pct": "42.86"}, "outliers": {"dropped": 0, "flagged": 2, "winsorized": 0}, "parse_errors": 0, "stats": {"assumption": "基于清洗后非缺失有效记录；未填补；未对聚合表推断总体参数", "max": "1200", "mean": "340.625", "median": "81.25", "min": "0", "n_missing": 3, "n_valid": 4, "std_sample": "576.932892544705", "sum": "1362.5", "unit": "mg/L"}, "text_repairs": {"encoding_repair": 0, "whitespace_normalize": 0}}, "measured_date": {"date": {"ambiguous": 0, "parsed": 8, "unparsed": 0}, "missing": {"by_type": {}, "count": 0, "lod_values": [], "rate_pct": "0.00"}, "text_repairs": {"encoding_repair": 0, "whitespace_normalize": 0}}, "note": {"missing": {"by_type": {"录入缺失": 1}, "count": 1, "lod_values": [], "rate_pct": "14.29"}, "text_repairs": {"encoding_repair": 0, "whitespace_normalize": 0}}, "sample_id": {"missing": {"by_type": {}, "count": 0, "lod_values": [], "rate_pct": "0.00"}, "text_repairs": {"encoding_repair": 0, "whitespace_normalize": 1}}}, "outliers_total": 2, "rows_in": 8, "rows_out": 7}}}
<<<END_REPORT_METRICS_JSON>>>
