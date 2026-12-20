# SUBMISSION：科研数据清洗 Skill（scientific-data-cleaning，v3.0.1）

## 好任务

科研数据进入分析前必须经过清洗：仪器导出的宽表列名是缩写，缺失值有的写成空格、有的写成 -999；同一批数据单位不一（mg/L 与 μg/mL 混用）；异常值可能是真实高值，也可能是录入失误；数据质量报告最后一页的数字常与清洗后的表对不上。现有 Agent 的典型做法——不读数据字典、按列均值一填了之、把"未检测"与"0"混为一谈、只按整行相等去重、报告数字靠手写——每一条都会把清洗误差变成下游分析里的"实验结果"。

本作品解决的真问题：让一个 Agent 在拿到"字典 + 单位/QC 规则 + 清洗工单 + 显式注入的存储/编码故障"的科研数据清洗任务时，**一次做对、反复做对、且每一步都能被第三方复核**。判断标准不是代码行数，而是三件事：每个字段的处理是否有明确规则和依据；清洗后的数据能否直接支撑下游统计；整个过程能否按记录复跑并逐字段核对。

## 好作品

作品是一个可被 Agent 加载的 Skill（`SKILL.md` v3.0.1，YAML frontmatter `name/description` + 可执行协议）+ 配套文本资源（脚本、规则速查、模板、合成示例、测试、基准），全部 UTF-8 文本，总量约 200KB、≤50 个文件。

**怎么用**：评估器将 SKILL.md 安装在 `/skills/weekly-skill` 后，Agent 处理固定案例时按协议执行——**首选一键 `--auto`**：`python /skills/weekly-skill/scripts/run_cleaning.py --auto /input --workdir /app/work/run --out /app/output --strict`，自动扫描 `case.json`/字典/工单/数据表，推断 CONFIG（字段单位、QC 范围、多表逐表覆盖、跨表主键、去重、缺失码），运行并回填 `output_contract`；工单有特殊规则时改用人工 CONFIG 路径。

**v3 核心能力**（相对 v2 新增）：
- **单元格级乱码修复**：`cp1252/latin-1→utf-8`（优先）/`→gb18030`（CJK 证据约束），最多 2 轮处理双重编码；零宽/NBSP/空白清理；原值存 `<字段>__raw`、逐条 change_log；合法拉丁文本不误修。
- **单位别名归一化**：`mg l-1`/`mg·L⁻¹`/`ug/mL`/`℃`/`uM` 等写法归一；主键规范化 `units` flag 处理"单位写法不一致"的近似重复；Decimal 换算 + `roundtrip_ok`。
- **跨表主键对齐**：`cross_table_report.json` / `cross_table_conflicts.csv` / `merged_master.csv`；多表共享 id、逐表单位覆盖与 canonical 单位统一、重叠字段 match/mismatch/partial_missing，冲突不自动裁决。
- **output_contract 自动核对**：读取 `case.json` 的 `output_contract`，已存在记 `present`、语义映射记 `auto_filled`、无法确定填 `null` 并记 `unresolved`（不臆造），写 `output_contract_check.json`。
- **纯标准库回退**：无 pandas 时 `--auto` 自动切换 `minimal_run.py`（CSV/TSV/SQLite）。
- 保留 v2 的可复核闭环：缺失四类分型不填补、真值 0 保留、异常三判据（bounds+IQR+MAD）默认只标、drop/winsorize 须工单授权、日期 ISO 化/歧义不猜、近似去重与冲突表、报告内嵌指标块 + 重读清洗表重算对账 + `--strict` 退出码 4、确定性重跑、证据清单、38 项单测 + 金标准。

**关键流程**：盘点（case.json/task.md/字典/工单，提取 output_contract）→ 原始快照与编码/分隔符判定 → 文本/乱码修复 → 缺失分型 → 数值解析/单位别名与换算 → 日期 ISO 化 → 主键去重/冲突 → 异常诊断与决策 → 跨表对齐 → 描述性统计 → 图表（若配置）→ 质量报告与真对账 → 契约核对 → 证据清单 → 交付 `/app/output` → 自检（38 项单测、`verify_evidence.py`、确定性哈希一致）。

**输入输出**：输入为 `/input` 中的案例材料（case.json、task.md、数据表、字典、工单；支持 CSV/TSV/XLSX/SQLite）；输出为 `cleaned_*.csv`、`rules.csv`、`change_log.csv`、`dropped.csv`、`outliers.csv`、`conflicts.csv`、`quality_issues.csv`、`cross_table_report.json`、`cross_table_conflicts.csv`、`merged_master.csv`（启用跨表时）、`quality_report.md`、`report_metrics.json`、`report_reconciliation.json`、`output_contract_check.json`、`charts/`、`scripts/`、`evidence_manifest.json`、`result.json`（含 case_id、output_contract 全字段与核对摘要）、`run_manifest.json`、`run_log.txt`。

**适用条件**：结构化表格清洗（CSV/TSV/Excel/SQLite/PDF 表格转录），材料含字典或工单。**不适用**：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失填补（工单明确要求除外）。异常处理矩阵覆盖空表、全列缺失、编码无法判定、单位不明、主键冲突、异常决策未授权、配置错误、对账不一致、文件损坏、PDF 无文本层、查询失败、无 pandas 环境与权限不足。

**版本**：v3.0.1（v1 平台 70.6667 → v2 平台 74 → v3 补强编码修复、跨表、单位别名、一键模式、契约核对、标准库回退；v3.0.1 增加彩排修复：三表混合单位、GBK/UTF-16 文件、内嵌字典、`id`/`required_outputs` 回退、数值字段字典线索升级、可移植契约来源路径、SKILL.md 内联 result.json 骨架；详见 CHANGELOG.md）。

## 好效果

**对照逻辑**：平台以"基础 Agent（无 Skill）vs 加载本 Skill 的 Agent"在相同三个固定案例上运行；正式评分以平台为准。本 Skill 针对基础 Agent 的已知失败逐类设防：不读字典 → 协议与 `--auto`/`suggest_config` 强制引用字典行定位；均值填补与 0/未检测混淆 → 禁止填补、四类缺失分型、LOD 只认授权替代；编码/乱码不修 → 文件级 + 单元格级证据修复并留痕；单位写法与多表单位不一致 → 别名归一 + 逐表覆盖 + canonical 单位统一；近似重复残留 → 近似主键分组 + conflicts.csv；异常值无依据 → 判据+决策+理由逐条落表；报告数字与表不符 → 脚本生成 + 重读清洗表重算对账；契约字段漏填 → 自动核对与记录 unresolved；失败覆盖原文件 → 旧输出备份、原快照只读。

**本地可核验证据（非平台官方分数）**：
- 单测：`python -m unittest discover -s tests` → 38 项全部通过（含 v3 乱码/单位/逐表覆盖/`--auto`/跨表/契约/标准库回退/三表混合单位/GBK+UTF-16/内嵌字典与 required_outputs；原确定性重跑、对账防篡改、SQLite 只读、金标准回归）。
- 合成对照（`benchmark/report.md`，12 行合成数据、7 类注入故障、已知真值；数字由 `run_benchmark.py` 运行时计算，已标注为合成对照）：输出行 11→9（期望 9）、缺失格正确 0→3（期望 3）、重复移除 1→3（期望 3）、异常标记 0→2（期望 2）、单位换算正确 0→6（期望 6）、乱码/空白修复 0→3 格（期望 3）、报告与表一致 False→True、重跑逐字节一致 True→True。
- 合成多表案例（`tests/test_v3.py`）：7 个唯一键 / 4 个跨表键；table_b 自动 ng/mL→mg/L（factor 0.001）；conc match 2 / mismatch 1 写入冲突表；output_contract 9 字段 present 2 + auto_filled 6 + unresolved 1；标准库回退同样通过严格对账。
- 证据链：`evidence_manifest.json` 记录全部数据产物 sha256，`verify_evidence.py` 可复验。

**边界声明**：合成对照与示例输出只证明方法学差异与可复核性，不代表平台三案例得分；实际效果以平台复评与隐藏溯源为准。v1 获平台 70.6667/100，v2 获 74/100（评语均为 "Solid — refine for a more complete and rigorous solution"），v3 尚未提交平台。
