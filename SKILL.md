---
name: weekly-skill
description: 科研数据清洗与质量报告 Skill（v3.2.1）。用于处理已发表聚合表的转录数据、数据字典、逐指标单位/QC 规则与清洗工单：修复文件级编码与单元格级乱码、缺失分型（不填补）与自定义缺失码、数值解析与单位别名/量纲换算、日期 ISO 化、近似主键去重与冲突、异常值三判据与工单决策、跨表主键对齐与显式优先级、多 sheet XLSX 逐表读取、工单交付文件（CSV/TSV/XLSX/嵌套路径/语义列视图）、质量报告重算对账与可复现证据链。当任务涉及数据清洗、数据质量报告、缺失/异常/重复/单位/日期/编码故障处置、跨表一致性核对或 output_contract 交付时使用。
---

# 科研数据清洗协议 v3.2.1（Scientific Data Cleaning, verifiable closed-loop）

本 Skill 安装在 `/skills/weekly-skill`。目标：在评测案例上交付**可复核、可复跑、可追溯**的清洗结果：清洗表 + 质量报告 + 逐字段规则/改动/异常/冲突明细 + 对账证据 + `result.json`（含 `output_contract` 全部字段）。

> 背景约束（来自题目组织方说明）：案例是**已发表聚合表的真实转录数据**，显式注入了**存储/编码故障**，并配有**数据字典、逐指标单位/QC 规则、明确清洗工单**。**不得推断总体统计量；不得填补缺失或无效源值。** 评分依据隐藏的来源/故障溯源核对；清洗决策必须能从工单/字典/证据追溯。

## 0. 规则优先级

1. 清洗工单（workorder）逐条要求；
2. 数据字典（字段含义、单位、QC 范围、缺失码、换算目标）；
3. `case.json` 的 `output_contract` 字段清单；
4. 本 SKILL 的兜底默认（保守：只标不猜、只修有证据的故障、不填补、不推断总体）。

## 1. 核心十条（内联自足；脚本不可用时也按此执行）

1. **先读后做**：先盘点输入文件、字典、工单、`case.json`，把每条字段规则写明 `basis`（字典/工单行号或原文）。
2. **不填补、不推断**：缺失/无效源值只标注类型；`<LOD/ND` 只记阈值与语义；绝不填补、不插值、不推断总体。真值 `0` 必须保留为 0。
3. **有改动必留痕**：数值源列、日期源列、主键源列保持可逆；文本修复的原值放 `<字段>__raw`，所有改动逐条写 `change_log.csv`（row_id/field/raw/new/action/rule_id/basis），规则写 `rules.csv`。
4. **编码/存储故障双层修复**：文件级 `detect_encoding()`（utf-8-sig→utf-8→gb18030→big5→cp1252→latin-1→utf-16）+ 单元格级 `repair_mojibake()`（cp1252/latin-1↔utf-8/gb18030，最多 2 轮处理双重编码；UTF-8 方向优先）。同时清理零宽字符 `U+200B/200C/200D/FEFF/2060`、NBSP/全角空格与首尾空白。合法拉丁文本（`Müller`/`café`）不得误修；出现 `�` 无法判定时保持原样并标 `encoding_uncertain`。
5. **缺失分型**：支持 `missing_codes`/`missing_types`/`missing_type`；未显式映射时语义默认：`<LOD/<LOQ/<DL/BDL/低于检出限` → 低于检出限；`ND/未检出` → 未检测；其余非空未识别码 → 录入缺失。空串与缺失码都只标注，`<字段>__missing_type` 记录类型。
6. **数值解析**：全角数字、千分位、逗号小数点、科学计数法；解析失败标 `parse_errors` 与 `<字段>__parse_flag`，**不修补、不替换**；解析成功写 `<字段>__num`（全精度、去尾零、不用科学计数法）。
7. **单位与换算**：先把写法归一到规范单位（`mg l-1`/`mg L−1`/`mg·L⁻¹`→`mg/L`；`ug/mL`/`µg/mL`/`ug ml-1`→`μg/mL`；`℃`→`°C`；`uM`→`μM`）。只执行字典/工单规定的 `convert_to`，用 `Decimal` 精确计算并做反向验证（`roundtrip_ok`），新增 `<字段>__<目标单位>` 列，源值源单位保留。单位未知不猜。
8. **重复与冲突**：按 `dedupe.keys` 规范化主键（`strip/casefold/fullwidth/remove_chars/units`）成组；保留规则 `most_complete/first/last` 必须显式；组内非键字段不一致不静默选值，写 `conflicts.csv` 并标 `needs_review=yes`；被删行写 `dropped.csv`（含保留行与依据）。
9. **异常值与 QC**：三判据 `bounds`（字典/工单物理上下限）+ `iqr`（Tukey 1.5×IQR）+ `mad`（修正 z，阈值默认 3.5）；默认 `decision=flag` 只标记不改值；只有工单显式授权（`outliers.basis_authorization` 非空）才可 `drop`/`winsorize`，否则自动降级为 `flag`。`outliers.csv` 逐行记录判据、决策、理由、依据。
10. **单一事实来源与可复跑**：质量报告由脚本从清洗表计算生成，内嵌机器可读指标块（`<<<REPORT_METRICS_JSON>>>`），并与 `report_metrics.json` 同源；`reconcile_outputs()` 重读清洗表重算行数/缺失/解析失败/异常/汇总统计并逐项比对（`report_reconciliation.json`）。`--strict` 下对账不一致退出码 4。数据产物确定性（不含时间戳），易变元数据只进 `run_manifest.json`/`run_log.txt`；失败诚实记入 `failures` 且 `status=partial`。

## 2. 执行路径（优先一键 `--auto`，必要时人工 CONFIG）

### 2.1 一键自动（首选；扫描 `case.json`/字典/工单/数据表 → 推断 CONFIG → 运行 → 填 `output_contract`）

```bash
python /skills/weekly-skill/scripts/run_cleaning.py --auto /input \
  --workdir /app/work/run --out /app/output --strict
```

- 支持输入：CSV/TSV（自动编码与分隔符探测）、XLSX（openpyxl；多 sheet 自动逐 sheet 建表，单 sheet 保持文件名）、XLS（需 `xlrd`，缺失时记 failure）、SQLite（只读 `mode=ro`，自动取首表或按 `query`）。XLSX 依赖缺失时自动跳过并记 failure，其余表继续。
- `--auto` 会自动：按字典小节/表名匹配字段单位与 QC 范围（多表同名字段可各自不同单位，写入 `table_fields`）；对多表共有的数值字段选 canonical 单位并自动补 `convert_to`；对多表共享 id 推断 `dedupe` 与 `cross_table`；扫描标准及字典/工单"缺失码"行中的自定义缺失码；解析工单明确的异常值删除/盖帽、去重保留首/末条与跨表优先级规则（写入配置并留 `basis_authorization`）；写出 `workdir/auto_config.json`。
- **工单指定交付文件/列**：从 task/workorder/字典文本中解析"输出/交付/生成/列："语境下明确写出的文件名与列清单，生成工单指定文件；支持 CSV/TSV（真正制表符）/XLSX 导出与相对子目录路径（如 `results/cleaned_data.tsv`）；核心产物（`result.json`/`quality_report.md` 等）直接确认存在；列名按规范化匹配（如 `conc_mgL` ↔ `conc__mg/L`）并结合字典中文标签/单位生成语义别名（如 `样品编号`、`质量浓度`、`浓度(mg/L)`），同时支持 `## 输出列`/`## Columns` 小节下的多行项目符号清单；全部命中时输出列视图，部分命中回退整表并记缺失列，无法确定映射记入 `workorder_spec.json` 的 `unresolved`，不覆盖核心产物、不臆造内容；无 pandas 时 XLSX 导出记 `xlsx_export_unavailable`。
- 运行后自动读取 `case.json` 的 `output_contract`，逐字段核对 `result.json`：已存在的记 `present`，按语义映射自动填充的记 `auto_filled`，无法确定的填 `null` 并记 `unresolved`（**不臆造内容**）；同时写 `output_contract_check.json`。
- 若运行环境无 pandas：`--auto` 自动回退到 `scripts/minimal_run.py`（纯标准库，支持 CSV/TSV/SQLite，不含图表）。

### 2.2 人工 CONFIG（工单有特殊规则、自动推断不满足时必须使用）

- 从字典生成草稿：`python scripts/suggest_config.py --case-dir /input --out /app/work/config.py`，按字典核对后再运行：
  `python scripts/run_cleaning.py /app/work/config.py --workdir /app/work/run --out /app/output --strict`
- CONFIG 关键键：`case_id`、`inputs`（`path/kind/name/encoding/sep/query/sheet`）、`fields`、`table_fields`（逐表覆盖，深合并 `convert_to/outliers/missing_types`）、`missing_codes`、`dedupe`、`outliers`（每字段）、`cross_table`、`charts`、`workorder`、`workorder_outputs`（显式指定 `{file,source,columns}` 别名）、`workorder_spec`（工单自动解析结果）、`case_json`、`seed`。
- 字段核心键：`kind`（id/number/text/date）、`unit`、`qc_min/qc_max`、`convert_to{unit,factor}`、`missing_codes/missing_types/missing_type`、`lod_value/lod_policy`、`date_formats`、`thousands/decimal_comma`、`outliers{methods,iqr_k,mad_threshold,decision,basis_authorization,basis}`、`basis`。
- 跨表：`cross_table{enabled,keys,key_norm,remove_chars,field_map,canonical_units,compare_fields,priority_tables,basis}`；输出 `cross_table_report.json`、`cross_table_conflicts.csv`、`merged_master.csv`，并在质量报告写入"跨表主键对齐"小节；`priority_tables` 来自工单显式优先级时（含“以 table_a 为准”单表表述，自动置首并补齐其余表），冲突记录的 canonical 值按优先级首选表取值并记 `priority_resolutions`；无 pandas 的 `minimal_run.py` 回退执行同一优先级规则。

### 2.3 自检（交付前必做）

```bash
python /skills/weekly-skill/scripts/verify_evidence.py /app/output       # 复验 evidence_manifest.json 的 sha256/bytes
python -m unittest discover -s /skills/weekly-skill/tests               # 42 项单测 + 金标准（当前版本）
```

## 3. 字段级兜底规则速查

| 主题 | 规则 |
|---|---|
| 编码/乱码 | 文件级探测后用该编码读；单元格级 `cp1252/latin-1→utf-8`（优先）、`→gb18030`（候选 CJK≥2）；零宽/NBSP/strip；原值 `<字段>__raw`、标记 `<字段>__repair_flag` |
| 缺失 | 四类分型（录入缺失/低于检出限/未检测/不适用）只标注；`<字段>__missing_type`；空值与缺失码不参与统计；LOD 替代仅在 `lod_policy` 且工单授权时，逐行写 `__lod_limit` 与 change_log |
| 数值 | 去空白、全角数字映射、千分位/逗号小数、`1.2e3`、`<0.05`（阈值另记）；解析失败不修；真值 0 保留 |
| 单位 | 别名归一 + 字典规定换算；Decimal；`roundtrip_ok`；`<字段>__<目标单位>`；支持质量/摩尔浓度、质量、体积、长度、质量分数（%↔ppm↔ppb↔mg/kg）、时间（s/min/h）、流速（L/min↔mL/min↔μL/min）、计数浓度（CFU/mL↔CFU/L、copies/mL↔copies/L、IU/mL↔IU/L）量纲内换算，跨量纲与不同分析物拒绝；未知单位跳过换算并标 uncertainty |
| 去重 | 键规范化后成组；`keep` 显式；冲突表 `conflicts.csv`（values_json/distinct_values_json/needs_review）；`dropped.csv` 记 duplicate_of 与 keep_rule |
| 异常 | bounds+IQR+MAD 三判据；默认仅 flag；drop/winsorize 需授权，否则降级；`outliers.csv` 含 criterion/decision/rationale/basis |
| 日期 | 字典 `date_formats` 优先，默认 `YYYY-MM-DD/YYYY/MM/DD/YYYY.MM.DD/YYYY年M月D日`；多格式解析出不同结果时判歧义，`<字段>__date_flag=date_ambiguous:...`，不猜；成功写 `<字段>__iso` |
| 数据库 | SQLite 只读 URI `file://...?mode=ro`；显式 `query`；坏查询记 failures 继续其余表 |
| 跨表 | 规范化主键注册；重数字段统一到 canonical unit（可用 `convert_to` 列或内置量纲倍率）；重叠字段比对输出 match/mismatch/partial_missing；默认不自动裁决跨表冲突，写 `cross_table_conflicts.csv` 待人工复核；若工单明确优先级表，canonical 值按优先级首选表取值并在报告/冲突表记录 `priority_*` |
| 工单输出 | 只解析明确写出的交付文件名/列清单；核心产物确认存在；表名/单表/合并主表映射别名；支持 CSV/TSV（真正制表符）/XLSX 导出、相对子目录、字典中文标签/单位语义列别名；列名规范化匹配，全部命中写列视图，否则回退整表并记缺失列；无法映射写 `workorder_spec.json` unresolved；无 pandas 时 XLSX 记 `xlsx_export_unavailable` |
| 图表 | 仅当 `charts` 配置才画；数据取自清洗表；CJK 字体自动探测；记录 charts/<file> 与行数 |

## 4. 输出物（全部写入 `--out`，默认 `/app/output`；确定性产物可复跑）

| 文件 | 内容 |
|---|---|
| `cleaned_<表名>.csv` | 清洗表：原列（文本已修复；源列可逆）+ `__missing_type`/`__num`/`__clean`/`__<目标单位>`/`__iso`/`__parse_flag`/`__repair_flag`/`__raw`/`flag_<字段>` 等派生列 |
| `rules.csv` | 逐表逐字段规则（action/params/basis/affected_rows），含 unit_alias_normalize、text_repair、outlier_qc |
| `change_log.csv` | 所有单元格改动（含 encoding_repair/whitespace_normalize/convert/date/winsorize/drop） |
| `dropped.csv` / `outliers.csv` / `conflicts.csv` | 去重/异常剔除行、异常判据与决策、组内冲突（需复核） |
| `quality_issues.csv` | 逐字段问题清单（缺失/解析失败/异常/冲突/换算等及动作） |
| `cross_table_report.json` / `cross_table_conflicts.csv` / `merged_master.csv` | 仅 `cross_table` 启用时：跨表键统计、字段一致性、冲突明细、合并主表 |
| `quality_report.md` | 人读质量报告；内嵌 `<<<REPORT_METRICS_JSON>>>` 机器可读指标块 |
| `report_metrics.json` | 同源指标（tables/summary/cross_table） |
| `report_reconciliation.json` | 重算对账（all_match/n_checks/mismatches/checks） |
| `evidence_manifest.json` | 输入与全部确定性产物的 sha256/bytes（`verify_evidence.py` 复验） |
| `result.json` | `case_id`、`skill_version`、`status`、`summary`、`artifacts`、`sources`、`uncertainty`、`change_records`、`failures`、`output_contract`（present/auto_filled/unresolved）与 `output_contract` 字段 |
| `output_contract_check.json` | 契约字段核对结果（仅 `case_json` 存在时）；`run_manifest.json`/`run_log.txt` 为易变元数据（排除在确定性哈希外） |
| `workorder_spec.json` | 工单指定输出核对（仅工单出现明确文件名/列时）：requested / satisfied（含来源与写出列）/ already_present / unresolved；工单别名文件同时列入 `result.json.artifacts.workorder` |

**`result.json` 最小骨架（无模板文件时按此逐字段填写；`output_contract` 声明的字段放顶层，一字不差）：**

```json
{"case_id": "<case.json 的 case_id/id>", "skill_version": "3.2.1", "status": "success|partial",
 "summary": {"rows_in": 0, "rows_out": 0, "missing_cells": 0, "parse_errors": 0, "outliers_flagged": 0,
             "duplicates_dropped": 0, "conflicts": 0, "text_repairs": 0, "cross_table_conflicts": 0, "cell_changes": 0},
 "artifacts": {"cleaned_table": ["cleaned_<表名>.csv"], "quality_report": "quality_report.md",
               "report_metrics": "report_metrics.json", "reconciliation": "report_reconciliation.json",
               "evidence_manifest": "evidence_manifest.json"},
 "sources": [{"name": "<输入名>", "sha256": "<sha256>", "bytes": 0}], "uncertainty": [], "failures": [],
 "output_contract": {"required": [], "present": [], "auto_filled": [], "unresolved": []}}
```

## 5. 异常处理矩阵

| 情形 | 处理 |
|---|---|
| 配置非法（缺 inputs/fields、factor 非数值等） | 退出码 3，打印逐条错误，不产出半成品 |
| 无可用输入表 | 写空交付物，`status=partial`，退出码 2 |
| 单个输入缺失/坏文件/坏 SQL | 记 `failures`，继续其余表；最终 `status=partial` |
| 对账不一致（报告/表/指标被改动） | `report_reconciliation.json` 记 mismatches；`--strict` 退出码 4 |
| 环境无 pandas | `--auto` 自动回退 `minimal_run.py`（CSV/TSV/SQLite；XLSX 记 failure） |
| 单位未知/不安全换算 | 跳过换算，标 `unit_uncertain`；报告说明 |
| drop/winsorize 无工单授权 | 自动降级为 `flag` 并记 warning |
| 日期歧义 | 不猜，标 `date_ambiguous`，保留原值 |
| `output_contract` 字段无法映射 | 写 `null`，记入 `unresolved` 与 `output_contract_check.json`，不编造 |
| 工单指定文件/列无法映射 | 写 `workorder_spec.json` 的 `unresolved`（列缺失/多表歧义/核心产物未生成/XLSX 环境不可用），不臆造内容、不覆盖核心产物 |
| PDF 无文本层等无法读取的材料 | 记 `failures`/uncertainty，不凭猜测填写数值 |
| 权限/路径问题 | 记录错误并诚实失败，不做静默降级或覆盖源文件 |

## 6. 预算纪律（64 次模型请求 / 900 秒 / 每响应 16384 tokens）

- 优先 `--auto` 一步完成（1–2 次工具调用即可产出全部交付物）；再读 `result.json` 与 `quality_report.md` 摘要核对。
- 批量读文件、只读关键字段；不把整表/长日志贴进上下文；单个案例模型请求尽量 ≤8 次。
- 超时优先保证 `result.json` + 清洗表 + 质量报告 + 对账/证据文件完整写入 `/app/output`。

## 7. 配套资源与命令

- `scripts/run_cleaning.py`（主流水线 v3.2.1）、`scripts/units.py`（单位别名/量纲换算）、`scripts/workorder_spec.py`（工单输出文件/列解析与别名/格式生成）、`scripts/suggest_config.py`（`--case-dir` 自动配置与工单规则提取）、`scripts/minimal_run.py`（纯标准库回退）、`scripts/verify_evidence.py`（证据复验）。
- `reference/`：`missing_value_codes.md`、`unit_conversions.md`、`unit_aliases.csv`、`outlier_rules.md`、`date_rules.md`、`encoding_repair.md`、`chart_stat_rules.md`。
- `templates/`：`quality_report.md`、`result.json`、`uncertainty_register.csv`、`data_dictionary_template.md`。
- `examples/`：`synthetic_dirty.csv`、`synthetic_dictionary.md`、`config_example.py`、`example_invocation.md`、`sample_output/`（合成示例输出，供格式参照；非官方数据）。
- `tests/`：42 项 unittest（`test_pipeline.py` 26 + `test_v3.py` 16）+ `gold/` 金标准哈希；`benchmark/` 合成对照（基线 vs Skill）。
- 公开仓库：https://github.com/8731030lu/scientific-data-cleaning-skill

> 若评估环境只注入本 SKILL.md 文本、没有脚本目录：直接按第 1 节十条与第 3 节速查人工执行，同样在 `/app/output` 产出清洗表、`report.json` 等契约文件、改动记录与质量报告；保持"不填补、不推断总体、有改动必记录、报告数字与表一致"。
