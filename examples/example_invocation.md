# 最小调用示例（合成数据，仅示意，不是任何正式案例的答案）

本示例展示 v3.2.0 完整调用：合成脏数据 + 合成字典 → 自动/人工配置 → 运行 → 输出（含编码修复、
异常值决策、日期 ISO 化、冲突表、跨表对齐、真对账、契约核对、证据清单）。

## 0. 一键自动模式（正式案例首选）

```bash
python /skills/weekly-skill/scripts/run_cleaning.py --auto /input \
  --workdir /app/work/run --out /app/output --strict
```

`--auto` 会扫描 `/input`（case.json / 字典 / 工单 / 数据表），生成 `workdir/auto_config.json` 并运行；
若 case.json 含 `output_contract`，自动填充/核对并写 `output_contract_check.json`。无 pandas 时自动回退
`scripts/minimal_run.py`（CSV/TSV/SQLite）。也可先单独查看推断配置：

```bash
python scripts/suggest_config.py --case-dir /input --out /app/work/auto_config.json
```

## 1. 输入（examples/synthetic_dirty.csv + examples/synthetic_dictionary.md）

`synthetic_dirty.csv`（8 行，含近似重复、哨兵缺失、真值 0、`<LOD`、科学计数法、越界、全角 NA）：

```csv
sample_id,conc_mgL,measured_date,note
S-01,12.5,2023-01-05,
s-01 ,12.500,2023-01-05,duplicate of S-01 with space/case noise
S-02,-999,2023/1/6,missing sentinel
S-03,0,2023-01-07,"true zero, keep as 0"
S-04,<LOD,2023-01-08,below detection limit
S-05,1.2e3,2023-01-09,scientific notation
S-06,150,2023-01-10,"out of physical range (QC max 100)"
S-07,ＮＡ,2023-01-11,fullwidth NA
```

`synthetic_dictionary.md` 为合成数据字典（每字段单位/范围/缺失码/换算目标，仅示意）。

## 2. 从字典生成配置草稿（可选）

```bash
python scripts/suggest_config.py examples/synthetic_dirty.csv \
  --dictionary examples/synthetic_dictionary.md --case-id example-synthetic --out config_draft.py
```

草稿推断结果（实测）：`sample_id`=id、`conc_mgL`=number/unit=mg/L/qc 0–100/convert_to μg/mL、
`measured_date`=date、`note`=text；每条规则 basis 含 `L6: ...` 行号定位。草稿需人工核对后使用。

## 3. 配置（examples/config_example.py，节选）

```python
CONFIG = {
  "case_id": "example-synthetic",
  "inputs": [{"path": "synthetic_dirty.csv", "kind": "csv", "encoding": "auto", "sep": "auto",
              "name": "synthetic_dirty"}],
  "missing_codes": ["", "-999", "NA", "N/A", "null", "<LOD", "ＮＡ"],
  "fields": {
    "sample_id": {"kind": "id", "id_field": True, "basis": "示例字典 §2: 样品编号，主键"},
    "conc_mgL": {"kind": "number", "unit": "mg/L", "qc_min": 0, "qc_max": 100,
                 "convert_to": {"unit": "μg/mL", "factor": "1"},
                 "missing_types": {"-999": "录入缺失", "<LOD": "低于检出限", "ＮＡ": "录入缺失"},
                 "outliers": {"methods": ["bounds", "iqr", "mad"], "decision": "flag"},
                 "basis": "示例字典 §3: 浓度，范围 0-100 mg/L；工单 §3 换算为 μg/mL"},
    "measured_date": {"kind": "date", "basis": "示例字典 §4: 采样日期"},
    "note": {"kind": "text", "basis": "示例字典 §5: 备注"},
  },
  "dedupe": {"keys": ["sample_id"], "key_norm": ["strip", "casefold", "fullwidth"],
             "remove_chars": [" ", "-", "_"], "keep": "first", "basis": "示例工单 §4"},
  "charts": [{"type": "bar", "x": "sample_id", "y": "conc_mgL__num",
              "out": "conc_by_sample.png", "title": "浓度按样品（示例）"}],
}
```

## 4. 调用

```bash
python scripts/run_cleaning.py examples/config_example.py --workdir examples/work --strict
python scripts/verify_evidence.py examples/work/out
```

退出码：0 成功；2 无可用输入表；3 配置校验失败；4 对账不一致（--strict）。

## 5. 示意输出（合成示例实测结果；标注为示例）

- `cleaned_synthetic_dirty.csv`：8 行入、7 行出（`s-01` 归并到 `S-01`）。
  - 缺失分型：`S-02` 录入缺失、`S-04` 低于检出限、`S-07` 录入缺失；`S-03` 真值 0 保留为 `0`。
  - 数值：`1.2e3`→`1200`；`conc_mgL__μg/mL` 换算列与 `roundtrip_ok=True`；原值列保留。
  - 日期：`2023/1/6`→`2023-01-06T00:00:00`（`measured_date__iso`）；无歧义。
  - 异常：`S-05`（1200）命中 bounds;iqr;mad、`S-06`（150）命中 bounds → `flag_conc_mgL=outlier(...)`、`outliers.csv` 记录判据/决策=flag/理由（默认只标记保留原值）。
  - 冲突：`conflicts.csv` 记录 `note` 字段在重复组内的不同取值与 `needs_review=yes`。
- `quality_report.md`：内嵌 `<<<REPORT_METRICS_JSON>>>` 指标块；`report_reconciliation.json`：
  `all_match=true`（实测 17 项重算核对，n_mismatch=0）。
- `evidence_manifest.json`：输入与全部产物的 sha256；`verify_evidence.py` 返回 all_ok=true。
- `run_manifest.json`：created_at/耗时/版本/seed/确定性产物哈希表（重跑一致）。
- `examples/sample_output/`：上述合成示例的文本输出快照（不含 PNG 图表），仅供格式参照。

以上为示意说明，实际输出以运行结果为准；正式案例按 /input 中的字典与工单写 CONFIG，不得沿用示例参数。

## 6. 边界与限制

- 示例数据为人工合成，非任何正式案例答案；不得把示例数字写进正式交付物。
- 脚本对 PDF 表格不直接解析（先 pdftotext/渲染转录，再走本流水线）。
- 乘法型单位换算受支持；温度等加法型换算需在脚本中显式实现并记 change_log。
- 未授权时不做 drop/winsorize、不做 LOD 替代、不做任何缺失填补。
- v3 新增：单元格级乱码修复（证据不足不修）、单位别名归一、跨表对齐（冲突只报告不裁决）、
  纯标准库回退（无图表/XLSX）。
