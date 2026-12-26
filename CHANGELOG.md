# 变更日志（CHANGELOG）

## v3.2.1 — 2026-12-26（工单多行列清单 + 单表优先级 + 标准库优先级一致，未提交）

在 v3.2.0 已推送 GitHub（main `699400c`、tag/Release v3.2.0、Ubuntu CI 双矩阵通过）后，按提交前审计补两项工单解析缺口：
- **多行/项目符号列清单**：`workorder_spec.py` 识别 `## 输出列`/`## Columns`/`columns:` 等小节标题，小节内 `- col`、`* col`、编号列表、裸行及逗号分隔清单解析后合并到对应输出文件（标题行不再误吞“输出列”作为列名）；仍保留单行 `列：` 规则与整表回退/未命中列记录。
- **单表优先级表述**：`suggest_config.extract_workorder_rules()` 对“以 table_a 为准 / prefer table_a”等只提及一个表名的优先级语句，将 `table_a` 置于 `priority_tables` 首位并按 `tables` 顺序补齐其余表；多表优先级排序与否定句过滤保持不变。
- **标准库回退一致**：`minimal_run.py` 跨表对齐同步实现 `priority_tables`：mismatch 时 canonical 取首选表值、`priority_resolutions` 计数、冲突表增加 `priority_table/priority_value`、merged 增加 `<field>__resolved_by`，`needs_review` 标 `no`。
- **测试**：扩展既有 v3.2 端到端测试（不新增测试文件/方法，总数仍 42）：工单新增 `## 输出列` 项目符号文件 `cleaned_bullets.csv` 并核对列投影；跨表工单改为单句“以 table_a 为准”并断言 `priority_tables=["table_a","table_b"]`；增加 `minimal_run.py -S` 回退断言（冲突 1、`priority_resolutions=1`、A1 canonical=12、`resolved_by=table_a`）。
- **版本与文档**：版本统一为 v3.2.1（SKILL/README/README_EN/SUBMISSION/templates/examples/benchmark/CHANGELOG/UNITS 参考未变），重新生成金标准、示例输出与 benchmark；包仍为 49 文件（≤50），不提交 Playground。

## v3.2.0 — 2026-12-26（交付格式/工单规则/缺失码/量纲补全，未提交）

在 v3.1.0 平台评分 77/100（attempt 181032，较此前 74 提升 3 分，仍无案例级分项反馈）后，按代码审计的静默缺口做定向加固：
- **工单交付格式补全**：`workorder_spec.py` 支持 `.tsv` 真正制表符输出（修复此前 CSV 内容写入 .tsv 的问题）、`.xlsx` 别名导出（延迟导入 pandas+openpyxl；无 pandas 标准库回退记 `xlsx_export_unavailable`）、保留相对子目录路径（如 `results/cleaned_data.tsv`，拒绝 `..`/绝对路径）、列清单解析保留单位括注（`浓度(mg/L)`）并排除误捕获的文件名 token。
- **语义列别名**：字典定义行提取中文短标签（如 `样品编号`/`质量浓度`/`备注`，并生成“浓度”后缀别名），`build_field_aliases()` 结合字段单位/`convert_to` 将标签、`标签+单位`、`标签(单位)` 映射到 `字段__clean/__num/__<单位>` 候选列；多字段同名别名按歧义丢弃；`apply_workorder_outputs` 支持别名解析。
- **自定义缺失码**：`suggest_config.py` 从字典/工单“缺失码/缺失值/missing codes”行动态提取额外缺失码（如 `-99/缺测/—`），保守过滤说明词与过长中文串；手动 `suggest()` 同步支持。
- **工单规则提取**：auto 模式解析明确的异常值 `drop/winsorize`（写入 `outliers.decision` 与 `basis_authorization`，避免被授权检查降级）、去重 `keep=first/last/most_complete`（支持单表显式主键去重）、跨表 `priority_tables`（`merged_master.csv` canonical 值按优先级首选表，`cross_table_report.json` 记 `priority_resolutions`，冲突表增加 `priority_table/priority_value` 列，`needs_review` 标 `no`）；否定/仅标记语句不误判。
- **单位量纲扩展**：新增时间（s/min/h）、流速（L/min↔mL/min↔μL/min）、计数浓度（CFU/mL↔CFU/L、copies/mL↔copies/L、IU/mL↔IU/L）；不同分析物（CFU vs copies vs IU）拒绝换算；`reference/unit_aliases.csv` 与 `unit_conversions.md` 同步。
- **旧格式与说明**：`requirements.txt` 增加可选 `xlrd>=2.0`（`.xls` 读取；缺失时记 failure）；依赖说明统一为“语法兼容 Python 3.10+，固定完整依赖栈需 Python 3.12+”。
- **测试与跨平台**：新增 2 项端到端测试（工单 TSV/XLSX/嵌套路径/中文语义列别名/自定义缺失码 + 标准库回退；工单异常删除/去重保留最后/跨表优先级 + 新量纲断言），总测试 **42 项**；黄金哈希改用 `sha256_lf`（CRLF→LF 归一）并重生成 `expected_hashes.json`；CI 模板矩阵对齐固定依赖为 Ubuntu Python 3.12/3.13（GitHub Actions run 51730603292 两个矩阵任务均 success，此前 CI 配置见 v3.1.0 后续提交）。
- **提交策略**：本版先本地验证与 CI 复核，不直接提交 Playground；v3.1.0 提交包（49 文件、评分 77）另存保留。总文件数保持 49（未新增文件），满足 ≤50 文件约束。

## v3.1.0 — 2026-12-25（无反馈加固：工单输出契约 + 多 sheet XLSX + 量纲扩展，不提交）

在 v3.0.1 平台评分 74（attempt 172241，无案例级反馈）后，按本地可验证方向加固：
- **工单输出契约**：新增 `scripts/workorder_spec.py`（纯标准库）。从 task/workorder/字典文本解析"输出/交付/生成/列："语境下明确写出的交付文件名与列清单；核心产物（`result.json`/`quality_report.md` 等）确认已存在；按单表/表名/merged_master 映射生成别名文件；请求列名按规范化匹配（如 `conc_mgL` ↔ `conc__mg/L`），全部命中输出列视图，部分命中回退整表并记录缺失列；无法映射写 `workorder_spec.json` 的 `unresolved`，不覆盖核心产物、不臆造。主流水线与 `minimal_run.py` 均支持；`result.json` 增加 `workorder` 摘要与 `artifacts.workorder`。
- **多 sheet XLSX**：`suggest_fields` 自动模式读取工作簿全部非空 sheet，逐 sheet 建表（单 sheet 保持原文件名 stem；多 sheet 用 sheet 名安全化命名），`read_table` 支持按 sheet 名读取并记录；`requirements.txt` 增加 `openpyxl>=3.1`。
- **单位量纲扩展与消歧**：`units.py` 增加摩尔浓度、质量、体积、长度、质量分数（%↔ppm↔ppb↔mg/kg）量纲内倍率，跨量纲返回 None 拒绝换算；修复 `mm`（毫米）与 `mM`（毫摩尔）大小写归一冲突；支持 `mL min-1` 等写法；结果文本单位归一正则扩展至摩尔浓度。
- **测试**：新增工单输出别名与列视图（含标准库回退）、多 sheet XLSX 自动建表两项端到端测试，并在单位测试中扩展量纲与消歧断言；总测试 40 项；金标准、示例输出与 benchmark 同步重生成。
- **跨平台测试可移植性**：黄金哈希回归先做 CRLF→LF 归一（`sha256_lf`）并重生成 `expected_hashes.json`，使 Windows 与 Linux 运行结果可比；CI 模板矩阵调整为 Ubuntu Python 3.12/3.13，与固定依赖 Requires-Python 对齐。
- **提交策略**：本版仅本地验证与 dry-run，不向 Playground 提交；平台最佳保持 v2/v3.0.1 的 74 分。

## v3.0.1 — 2026-12-20（提交前彩排修复）

针对提交前隔离彩排与贴近题面的合成案例修复的问题：
- **数值字段推断升级**：高缺失率数值列（如 50% 为 `<LOD`）可能低于 0.6 数值占比阈值；若字典命中行含单位/QC 范围/换算目标线索，`suggest_fields()` 自动升级为 `number`（避免把 `<LOD` 标成“录入缺失”）。
- **缺失语义限制**：LOD/ND 语义自动映射与 `<0.05` 上限识别仅对 `number` 字段生效；文本字段中的“低于检出限”不再被误判为缺失；`missing_types` 显式键仍对任意字段生效。
- **契约/ID 容错**：`case_id` 兼容 `case_id/caseId/id/name`；契约兼容 `output_contract`、含 `contract` 的键、`required_outputs/requiredOutputs/outputs/output_fields`；`case.json` 内嵌 dictionary/workorder 文本可被自动解析；字典文本支持 `.json/.yaml/.yml`。
- **可移植性**：`output_contract_check.json` 与 `result.json.output_contract.source` 记录配置/相对来源（如 `case.json`），不再写入本机绝对路径。
- **SKILL.md**：新增 `result.json` 最小骨架（无模板文件时逐字段参照）；版本 v3.0.1。
- **测试**：新增 3 项彩排测试（三表 mg/L + μg/mL + ng/mL 混合单位与冲突；GBK/UTF-16 文件级编码；内嵌字典 + `required_outputs`/`id` 回退），总测试 38 项；金标准、示例输出与 benchmark 报告同步重生成。

## v3.0.0 — 2026-12-20（面向隐藏案例的故障覆盖与可执行性补强）

v2 平台实测 74/100（attempt 166200，outcome=partial，评语同为 "Solid — refine for a more complete and rigorous solution."），较 v1 +3.33。v3 针对"注入的存储/编码故障、多表同一样品、一键可执行、契约字段命中"补强。

### 新增能力
- **单元格级编码/存储故障修复**：`repair_mojibake()` 支持 cp1252/latin-1→utf-8（优先）与 →gb18030（CJK 证据约束），最多 2 轮处理双重编码；`sanitize_text()` 清理零宽字符、NBSP/全角空格与首尾空白；原值保留 `<字段>__raw`、标记 `<字段>__repair_flag`，逐条写 change_log。合法拉丁文本不误修。
- **单位别名归一化**：新增 `scripts/units.py` 与 `reference/unit_aliases.csv`；`mg l-1`/`mg·L⁻¹`/`mg L−1`→`mg/L`、`ug/mL`/`µg/mL`/`ug ml-1`→`μg/mL`、`℃`→`°C`、`uM`→`μM`；配置单位与 `convert_to.unit` 运行前归一；主键规范化新增 `units` flag（处理"单位写法不一致"的近似重复）。
- **跨表主键对齐**：`cross_table` 配置 + `_cross_table_align()` 输出 `cross_table_report.json`、`cross_table_conflicts.csv`、`merged_master.csv`；多表共享 id 注册、数值字段统一到 canonical unit（支持 `convert_to` 列或内置质量浓度倍率）、重叠字段逐键比对 match/mismatch/partial_missing，冲突不自动裁决。
- **逐表字段覆盖**：`table_fields` 深合并（`convert_to/outliers/missing_types`），允许不同表同名字段不同单位/QC 范围。
- **一键 `--auto` 模式**：`run_cleaning.py --auto CASE_DIR [--out DIR] [--strict]` 自动扫描 `case.json`/字典/工单/数据表（CSV/TSV/XLSX/SQLite），按字典小节与表名匹配生成 `auto_config.json`，运行并回填 `output_contract`；无 pandas 时自动回退 `scripts/minimal_run.py`。
- **output_contract 自动核对**：读取 `case.json` 的 `output_contract`，已存在字段记 `present`，按字段名+描述语义映射的记 `auto_filled`，无法确定的填 `null` 并记 `unresolved`（不臆造）；写 `output_contract_check.json`，并在 `result.json` 记录 `output_contract` 摘要。
- **纯标准库回退**：`scripts/minimal_run.py` 支持 CSV/TSV/SQLite 的核心清洗（缺类、数值、换算、日期、去重、异常 flag/授权决策、统计、报告、对账、跨表、契约、证据清单），无图表与 XLSX。
- **测试与基准扩展**：新增 `tests/test_v3.py`（9 项：乱码、单位别名、逐表覆盖、端到端修复、--auto、跨表、契约、无 case.json、标准库回退、确定性）；总测试 35 项；`benchmark/run_benchmark.py` 增加乱码/空白修复对照行并使用别名写法配置。
- **文档与生态**：SKILL.md v3.0.0 精简为 98 行/14KB（核心十条+速查内联自足）；新增 `README_EN.md`、`ci/github-actions-tests.yml`（GitHub Actions 工作流模板：当前 token 无 workflow scope，启用时复制到 `.github/workflows/` 即可）、`examples/sample_output/` 合成示例输出；更新 `reference/encoding_repair.md`、`reference/unit_conversions.md`、`templates/result.json`。

### 修复（v2 遗留审查发现）
- v2 只有文件级编码探测，无单元格级乱码修复 → 已实现并测试。
- v2 不读取 `case.json`/`output_contract`，依赖 Agent 手工合并 → 已自动读取/校验/填充/记录 unresolved。
- v2 多表共用一套 `fields`，无法表达"同一样品在三表单位不同" → `table_fields` + auto 单位统一。
- v2 无跨表对齐 → 已实现报告/冲突/合并主表。
- v2 无单位写法别名 → 已实现归一化与主键联动。
- v2 依赖 pandas 无回退 → `minimal_run.py`。
- v2 文档较长（17KB） → 精简至 14KB 并保留核心内联。

## v2.0.0 — 2026-12-16（可复核清洗闭环）
（内容见前版：真对账、确定性重跑、日期落地、异常三判据与决策、重复冲突、LOD、配置校验、26 项测试、基准、证据链。v1 平台得分 70.6667，v2 平台得分 74。）

## v1.0.0 — 2026-12-14（初始提交）
- `SKILL.md` 六条总原则 + 执行流程 + 字段级规则 + 异常矩阵 + 预算纪律。
- `scripts/run_cleaning.py`：缺失标注、数值解析、单位换算、去重、QC flag、报告生成。
- `reference/`、`templates/`、`examples/` 最小示例；GitHub 公开链接（`GITHUB_URL.txt`）。
- 平台得分 70.6667/100（outcome=partial，评语 "Solid — refine for a more complete and rigorous solution."）。
