# 最小调用示例（合成数据，仅示意，不是任何正式案例的答案）

本示例展示一次完整调用：输入 → 配置 → 运行 → 输出。全部数据为人工合成，标注为示例。

## 1. 输入（examples/synthetic_dirty.csv）

```csv
sample_id,conc_mgL,measured_date,note
S-01,12.5,2023-01-05,
s-01 ,12.500,2023-01-05,duplicate of S-01 with space/case noise
S-02,-999,2023/1/6,missing sentinel
S-03,0,2023-01-07,true zero, keep as 0
S-04,<LOD,2023-01-08,below detection limit
S-05,1.2e3,2023-01-09,scientific notation
S-06,150,2023-01-10,out of physical range (QC max 100)
S-07,ＮＡ,2023-01-11,fullwidth NA
```

## 2. 配置（examples/config_example.py，节选）

```python
CONFIG = {
  "case_id": "example-synthetic",
  "inputs": [{"path": "synthetic_dirty.csv", "kind": "csv", "encoding": "auto", "sep": ","}],
  "missing_codes": ["", "-999", "NA", "N/A", "null", "<LOD"],
  "fields": {
    "sample_id": {"kind": "id", "id_field": True, "basis": "示例字典: 样品编号为主键"},
    "conc_mgL": {"kind": "number", "unit": "mg/L", "qc_min": 0, "qc_max": 100,
                 "convert_to": {"unit": "μg/mL", "factor": "1"}, "basis": "示例字典: 浓度字段"},
    "measured_date": {"kind": "date", "basis": "示例字典: 采样日期"},
    "note": {"kind": "text"},
  },
  "dedupe": {"keys": ["sample_id"], "key_norm": ["strip", "casefold", "fullwidth"],
             "keep": "most_complete", "basis": "示例字典: 样品编号唯一"},
  "charts": [{"type": "bar", "x": "sample_id", "y": "conc_mgL__num",
              "out": "conc_by_sample.png", "title": "浓度按样品（示例）"}],
  "workorder": [
    {"step": 1, "action": "encoding_check", "basis": "示例工单 §1"},
    {"step": 2, "action": "missing_mark", "basis": "示例工单 §2"},
    {"step": 3, "action": "numeric_parse_unit_convert", "basis": "示例工单 §3"},
    {"step": 4, "action": "deduplicate", "basis": "示例工单 §4"},
    {"step": 5, "action": "qc_flag", "basis": "示例工单 §5"},
    {"step": 6, "action": "quality_report_reconcile", "basis": "示例工单 §6"},
  ],
}
```

## 3. 调用方式

```bash
python scripts/run_cleaning.py examples/config_example.py --workdir examples/work
```

## 4. 示意输出（节选，标注为示例）

`cleaned_synthetic_dirty.csv` 期望包含：`__row_id__`、源列（原值不动）、
`conc_mgL__num`（解析值，含 `1.2e3` → `1200`）、`conc_mgL__μg/mL`（换算值，原值与原单位保留，可逆）、
`conc_mgL__missing_type`（S-02 为录入缺失、S-04 为低于检出限、S-07 为录入缺失，按缺失码分型）、
`flag_conc_mgL`（S-05/S-06 标记 out_of_range，值不删除不改写）。`s-01` 组按 keep=first 保留 S-01，
`dropped.csv` 记录被移除行及其 duplicate_of。`quality_report.md` 的全部数字与
`report_reconciliation.json` 对账一致。以上为示意说明，实际输出以运行结果为准。

## 5. 边界与限制

- 本示例仅演示接口；正式案例按 /input 中的字典与工单写 CONFIG，不得沿用示例参数。
- 脚本对 PDF 表格不直接解析（PDF 先用 pdftotext 转录再走本流水线）。
- 乘法型单位换算受支持；温度等加法型换算在脚本中显式实现。
