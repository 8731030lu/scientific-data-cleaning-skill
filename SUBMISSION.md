# SUBMISSION：科研数据清洗 Skill（scientific-data-cleaning，v3.2.1）

## 好任务

科研数据进入分析前必须经过清洗：仪器导出的宽表列名是缩写，缺失值有的写成空格、有的写成 -999；同一批数据单位不一（mg/L 与 μg/mL 混用）；异常值可能是真实高值，也可能是录入失误；数据质量报告最后一页的数字常与清洗后的表对不上。现有 Agent 的典型做法——不读数据字典、按列均值一填了之、把"未检测"与"0"混为一谈、只按整行相等去重、报告数字靠手写——每一条都会把清洗误差变成下游分析里的"实验结果"。

本作品解决的真问题：让一个 Agent 在拿到"字典 + 单位/QC 规则 + 清洗工单 + 显式注入的存储/编码故障"的科研数据清洗任务时，**一次做对、反复做对、且每一步都能被第三方复核**。判断标准不是代码行数，而是三件事：每个字段的处理是否有明确规则和依据；清洗后的数据能否直接支撑下游统计；整个过程能否按记录复跑并逐字段核对。

## 好作品

作品是一个可被 Agent 加载的 Skill（`SKILL.md` v3.2.1，YAML frontmatter `name/description` + 可执行协议）+ 配套文本资源（脚本、规则速查、模板、合成示例、测试、基准），全部 UTF-8 文本，≤50 个文件、总量 ≤2MB。

**怎么用**：评估器将 SKILL.md 安装在 `/skills/weekly-skill` 后，Agent 处理固定案例时按协议执行——**首选一键 `--auto`**：`python /skills/weekly-skill/scripts/run_cleaning.py --auto /input --workdir /app/work/run --out /app/output --strict`，自动扫描 `case.json`/字典/工单/数据表（XLSX 多 sheet 自动逐 sheet 建表），推断 CONFIG（字段单位、QC 范围、多表逐表覆盖、跨表主键、去重、缺失码），运行、生成工单指定交付文件并回填 `output_contract`；工单有特殊规则时改用人工 CONFIG 路径。

**v3 核心能力**（相对 v2 新增）：
- **单元格级乱码修复**：`cp1252/latin-1→utf-8`（优先）/`→gb18030`（CJK 证据约束），最多 2 轮处理双重编码；零宽/NBSP/空白清理；原值存 `<字段>__raw`、逐条 change_log；合法拉丁文本不误修。
- **单位别名归一化**：`mg l-1`/`mg·L⁻¹`/`ug/mL`/`℃`/`uM` 等写法归一；主键规范化 `units` flag 处理"单位写法不一致"的近似重复；Decimal 换算 + `roundtrip_ok`。
- **跨表主键对齐**：`cross_table_report.json` / `cross_table_conflicts.csv` / `merged_master.csv`；多表共享 id、逐表单位覆盖与 canonical 单位统一、重叠字段 match/mismatch/partial_missing，冲突不自动裁决。
- **output_contract 自动核对**：读取 `case.json` 的 `output_contract`，已存在记 `present`、语义映射记 `auto_filled`、无法确定填 `null` 并记 `unresolved`（不臆造），写 `output_contract_check.json`。
- **纯标准库回退**：无 pandas 时 `--auto` 自动切换 `minimal_run.py`（CSV/TSV/SQLite）。
- **v3.1.0 无反馈加固**：工单指定交付文件/列清单解析（`workorder_spec.py`，必要时生成列视图或整表回退，`workorder_spec.json` 审计）；多 sheet XLSX 自动逐 sheet 建表（openpyxl）；单位量纲扩展（质量/摩尔浓度、质量、体积、长度、质量分数，跨量纲拒绝）；`mm` 与 `mM` 消歧；工单输出别名覆盖主流水线与标准库回退。
- **v3.2.0 交付与规则补全**：工单 `.tsv` 真正制表符、`.xlsx` 导出、相对子目录路径与字典中文标签/单位语义列别名；自定义缺失码动态提取；工单异常值 `drop/winsorize`（含 `basis_authorization`）、去重 `keep=first/last`、跨表显式优先级规则；单位新增时间/流速/计数浓度量纲；`.xls` 经 `xlrd` 可选依赖读取；黄金哈希跨平台换行归一与 Ubuntu Python 3.12/3.13 CI 通过。
- **v3.2.1 工单解析补强**：工单“输出列/columns”小节下的多行项目符号列清单（`- sample_id` 等）及裸行清单可解析到对应文件；跨表优先级支持“以 table_a 为准”单表表述（自动将其置于 `priority_tables` 首位并补齐其余表）；`minimal_run.py` 标准库回退同步实现跨表优先级（`priority_resolutions`、`priority_*` 列与 resolved_by 列）。
- 保留 v2 的可复核闭环：缺失四类分型不填补、真值 0 保留、异常三判据（bounds+IQR+MAD）默认只标、drop/winsorize 须工单授权、日期 ISO 化/歧义不猜、近似去重与冲突表、报告内嵌指标块 + 重读清洗表重算对账 + `--strict` 退出码 4、确定性重跑、证据清单、42 项单测 + 金标准。

**关键流程**：盘点（case.json/task.md/字典/工单，提取 output_contract 与工单交付文件/列要求）→ 原始快照与编码/分隔符判定 → 文本/乱码修复 → 缺失分型与自定义缺失码 → 数值解析/单位别名与量纲换算 → 日期 ISO 化 → 主键去重/冲突（支持工单 keep 规则）→ 异常诊断与决策（支持工单授权 drop/winsorize）→ 跨表对齐（支持工单优先级）→ 描述性统计 → 图表（若配置）→ 质量报告与真对账 → 结果/工单输出格式转换与契约核对 → 证据清单 → 交付 `/app/output` → 自检（42 项单测、`verify_evidence.py`、确定性哈希一致）。

**输入输出**：输入为 `/input` 中的案例材料（case.json、task.md、数据表、字典、工单；支持 CSV/TSV/XLSX 多 sheet/SQLite）；输出为 `cleaned_*.csv`、`rules.csv`、`change_log.csv`、`dropped.csv`、`outliers.csv`、`conflicts.csv`、`quality_issues.csv`、`cross_table_report.json`、`cross_table_conflicts.csv`、`merged_master.csv`（启用跨表时）、`quality_report.md`、`report_metrics.json`、`report_reconciliation.json`、`output_contract_check.json`、`workorder_spec.json` 与工单指定别名文件（工单出现明确文件名时）、`charts/`、`scripts/`、`evidence_manifest.json`、`result.json`（含 case_id、output_contract 全字段与核对摘要、workorder 摘要）、`run_manifest.json`、`run_log.txt`。

**适用条件**：结构化表格清洗（CSV/TSV/Excel/SQLite/PDF 表格转录），材料含字典或工单。**不适用**：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失填补（工单明确要求除外）。异常处理矩阵覆盖空表、全列缺失、编码无法判定、单位不明、主键冲突、异常决策未授权、配置错误、对账不一致、文件损坏、PDF 无文本层、查询失败、无 pandas 环境与权限不足。

**版本**：v3.2.1（v1 平台 70.6667 → v2 平台 74 → v3.0.1 平台 74/attempt 172241 → v3.1.0 平台 77/attempt 181032 → v3.2.0/v3.2.1 为在其上的无案例级反馈本地加固，未提交平台；v3.2.0 新增工单 TSV/XLSX/嵌套路径/语义列别名、自定义缺失码、工单异常/去重/优先级规则、时间/流速/计数浓度量纲与跨平台 CI；v3.2.1 补多行项目符号列清单、单表优先级表述与标准库回退优先级一致性；详见 CHANGELOG.md）。

## 好效果

**对照逻辑**：平台以"基础 Agent（无 Skill）vs 加载本 Skill 的 Agent"在相同三个固定案例上运行；正式评分以平台为准。本 Skill 针对基础 Agent 的已知失败逐类设防：不读字典 → 协议与 `--auto`/`suggest_config` 强制引用字典行定位；均值填补与 0/未检测混淆 → 禁止填补、四类缺失分型、LOD 只认授权替代；编码/乱码不修 → 文件级 + 单元格级证据修复并留痕；单位写法与多表单位不一致 → 别名归一 + 逐表覆盖 + canonical 单位统一；近似重复残留 → 近似主键分组 + conflicts.csv；异常值无依据 → 判据+决策+理由逐条落表；报告数字与表不符 → 脚本生成 + 重读清洗表重算对账；契约字段漏填 → 自动核对与记录 unresolved；失败覆盖原文件 → 旧输出备份、原快照只读。

**本地可核验证据（非平台官方分数）**：
- 单测：`python -m unittest discover -s tests` → 42 项全部通过（含 v3 乱码/单位/逐表覆盖/`--auto`/跨表/契约/标准库回退/三表混合单位/GBK+UTF-16/内嵌字典与 required_outputs/工单输出别名与列视图/多 sheet XLSX，以及 v3.2 工单 TSV/XLSX/嵌套路径/中文语义列别名/自定义缺失码与工单异常/去重/跨表优先级规则；原确定性重跑、对账防篡改、SQLite 只读、金标准回归）。
- 合成对照（`benchmark/report.md`，12 行合成数据、7 类注入故障、已知真值；数字由 `run_benchmark.py` 运行时计算，已标注为合成对照）：输出行 11→9（期望 9）、缺失格正确 0→3（期望 3）、重复移除 1→3（期望 3）、异常标记 0→2（期望 2）、单位换算正确 0→6（期望 6）、乱码/空白修复 0→3 格（期望 3）、报告与表一致 False→True、重跑逐字节一致 True→True。
- 合成多表案例（`tests/test_v3.py`）：7 个唯一键 / 4 个跨表键；table_b 自动 ng/mL→mg/L（factor 0.001）；conc match 2 / mismatch 1 写入冲突表；output_contract 9 字段 present 2 + auto_filled 6 + unresolved 1；标准库回退同样通过严格对账。
- 证据链：`evidence_manifest.json` 记录全部数据产物 sha256，`verify_evidence.py` 可复验。
- v3.1.0 新增彩排：工单指定 `cleaned_data.csv` 按请求列 `sample_id, conc_mgL, note` 输出列视图（`conc_mgL` 规范化匹配 `conc__mg/L`）；不存在的列写入 `workorder_spec.json` unresolved 并回退整表；两 sheet XLSX 自动拆为 t1/t2、共用 id 触发跨表对齐、t2 μg/mL→mg/L 换算。
- v3.2.0 新增彩排：工单 `results/cleaned_data.tsv` 真正制表符输出、中文标签列 `浓度(mg/L)`/`样品编号`/`质量浓度` 语义匹配、`.xlsx` 别名导出、自定义缺失码 `-99/缺测/—` 全部识别；工单异常值删除（999 被 drop）、重复保留最后一条（A1 保留 12）、跨表冲突按 table_a 优先裁决并记录 `priority_resolutions`。
- v3.2.1 新增彩排：工单 `## 输出列` 小节项目符号 `- sample_id` / `- 质量浓度` 正确投影到 `cleaned_bullets.csv`；工单单句“跨表冲突以 table_a 为准”解析为 `priority_tables=["table_a","table_b"]`；`minimal_run.py -S` 回退同样得到 1 个冲突、`priority_resolutions=1`、merged A1 conc canonical=12 且 `resolved_by=table_a`。

**边界声明**：合成对照与示例输出只证明方法学差异与可复核性，不代表平台三案例得分；实际效果以平台复评与隐藏溯源为准。v1 获平台 70.6667/100，v2 获 74/100（attempt 166200），v3.0.1 获 74/100（attempt 172241），v3.1.0 获 77/100（attempt 181032，评语均为 "Solid — refine for a more complete and rigorous solution"）；v3.2.0/v3.2.1 尚未提交平台。
