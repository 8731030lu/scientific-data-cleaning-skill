# 变更日志（CHANGELOG）

## v2.0.0 — 2026-12-16（可复核清洗闭环）

本版聚焦"可复核性"修复 v1 的可审查漏洞，不扩展格式数量。

### 修复（实证漏洞）
- **真对账**：新增 `report_metrics.json` 与质量报告内嵌机器可读指标块；`reconcile_outputs()` 重读清洗表重算行数、逐字段缺失数、解析失败数、异常数、统计量并逐项比对；不一致写 mismatches，`--strict` 返回退出码 4。移除 v1 中恒返回 None 的空断言。
- **确定性重跑**：质量报告去除时间戳；时间/耗时/命令/版本移入 `run_manifest.json`；同一输入两次运行的数据产物 sha256 完全一致（含 PNG，固定 PNG Software 元数据）。
- **日期处理落地**：显式 `date_formats` 解析→`__iso`；多格式歧义标 `date_ambiguous` 不猜；无法解析标 `date_unparsed`；无时区不补时区；原值保留。
- **异常值三判据与决策**：物理上下限 + Tukey IQR + MAD 修正 z；`outliers.csv` 记录判据/阈值/决策/理由/依据；默认 `flag`；`drop`/`winsorize` 须 `basis_authorization`，未授权自动降级并记 uncertainty。
- **重复冲突**：近似主键（空白/连字符/全角/大小写、可选时间窗）；`conflicts.csv` 记录组内字段不同取值、保留行与依据；数值等价不算冲突。
- **低检出限**：识别 `<LOD` 与 `<0.05` 类上限并记录 `lod_values`/`__lod_limit`；LOD 替代仅在工单授权（`authorized_by`）时执行并记 change_log。
- **配置校验**：`validate_config()` 对缺键、坏 factor、未知 kind、sqlite 缺 query 报错（退出码 3），未知字段键给警告。
- **分隔符探测**、**反向换算验证**（`roundtrip_ok`）、`quality_issues.csv`、`evidence_manifest.json`（`verify_evidence.py` 可复验）。

### 新增
- `scripts/suggest_config.py`：按数据字典文本推断字段级规则并附行号依据。
- `tests/`：26 项 unittest（缺失/数值/去重/异常/日期/校验/空表/坏文件/未知单位/SQLite 只读/分隔符/确定性/对账防篡改/LOD 替代/工具/金标准回归）。
- `benchmark/`：合成故障集上朴素基线 vs Skill 的公平对照（`run_benchmark.py`，输出 `report.md`）。
- `reference/outlier_rules.md`、`reference/date_rules.md`；`templates/uncertainty_register.csv`、`templates/data_dictionary_template.md`。
- `requirements.txt`、`LICENSE`、`CHANGELOG.md`、`templates/` 更新。

## v1.0.0 — 2026-12-14（初始提交）
- `SKILL.md` 六条总原则 + 执行流程 + 字段级规则 + 异常矩阵 + 预算纪律。
- `scripts/run_cleaning.py`：缺失标注、数值解析、单位换算、去重、QC flag、报告生成。
- `reference/`、`templates/`、`examples/` 最小示例；GitHub 公开链接（`GITHUB_URL.txt`）。
- 平台得分 70.6667/100（outcome=partial，评语 "Solid — refine for a more complete and rigorous solution."）。
