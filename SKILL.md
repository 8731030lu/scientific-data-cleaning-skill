---
name: weekly-skill
description: >
  Use when the task is scientific data cleaning and processing (科研数据清洗与处理): reading a data
  dictionary and cleaning workorder, then repairing encoding/delimiter faults, marking missing values
  (录入缺失/未检测/低于检出限/真值 0), deduplicating near-duplicate key records with conflict logs,
  parsing dates and converting units reversibly, diagnosing outliers with physical bounds + IQR + MAD
  and an explicit decision, and delivering a cleaned table plus a field-level quality report whose
  numbers are recomputed and reconciled against the table. Covers CSV/TSV/Excel/SQLite/PDF tables.
  Never impute missing values or infer population statistics unless the workorder explicitly requires it.
---

# 科研数据清洗协议 v2.0（Scientific Data Cleaning, verifiable closed-loop）

本文件是一套**可执行协议**。你（执行 Agent）对当前科研数据清洗任务必须按本协议执行；协议与任务描述冲突时，以输入材料中的**数据字典与清洗工单**为准，其次才是本协议。

运行时配套资源与 SKILL.md 位于同一目录（如 `/skills/weekly-skill/`）。若能访问，优先使用；若目录不可见或文件缺失，按第 3 节内联规则自行实现，协议效力不受影响。

**版本**: 2.0.0（相对 v1 补强：真重算对账、确定性重跑、日期实现、异常值三判据与决策、重复冲突、LOD 阈值、配置校验、测试与金标准）。

## 0. 适用与不适用

- **适用**：清洗/修复科研表格数据（CSV/TSV/Excel/SQLite/PDF 中的表格），材料含数据字典、单位/QC 规则或清洗工单。
- **不适用**：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失值填补（除工单明确要求）、论文写作。
- **核心场景**：本题固定案例是"已发表聚合表转录 + 注入的存储/编码故障 + 字典 + 逐指标单位/QC 规则 + 明确清洗工单"。目标是**忠实恢复**来源表数值并交付可复核证据，不是重新分析实验。

## 1. 六条总原则（每条都影响评分）

1. **字典与工单优先**：字段语义、单位、主键、QC 边界一律以数据字典与清洗工单为准；工单步骤顺序即执行顺序。冲突时在规则表记录冲突并写明选择理由。
2. **不推断、不填补**：缺失值与无效源值保持缺失并标注类型；禁止均值/中位数/回归填补；禁止对聚合表推断总体统计量；「未检测」「低于检出限」「录入缺失」「真值 0」四类严格区分，绝不混同。唯一例外：工单显式授权时做确定性替代（如 LOD/2），并逐格记 change_log。
3. **有改动必有记录**：每个单元格级改动写 change_log（行 ID、字段、原值、新值、动作、规则号、依据定位）；被去重/剔除的行写 dropped.csv；异常值写 outliers.csv；重复冲突写 conflicts.csv。
4. **单一事实来源 + 真对账**：质量报告数字由脚本从清洗表生成，**不得手写**；脚本必须重读清洗表重算并逐项比对报告内嵌指标块（不是空断言），不一致即报警、`--strict` 以退出码 4 失败。
5. **可复跑**：原始快照 + 输入 sha256 + 脚本版本 + 依赖版本 + 随机种子 + 日志；数据产物不含时间戳，**同一输入重跑数据产物逐字节一致**；时间/耗时/命令等易变元数据单独写入 run_manifest.json。
6. **诚实失败**：失败如实记录、保留部分成果（status=partial 并写限制）、绝不伪造数据或工具输出；对账不通过不得宣称一致。

## 2. 标准执行流程（每步有产出；预算纪律见第 6 节）

### Step 0 盘点（尽量 1 个请求）
1. 递归列出 `/input` 全部文件（含隐藏文件），记录路径与字节数；若有 `environment/resources.yaml` 读取之。
2. 全文读取 `/input/case.json` 与 `/input/task.md`。
3. 从 case.json 提取：`case_id`、材料清单、`output_contract`（若存在）。最终 result.json 必须包含 output_contract 的**全部字段**（键名一字不差），逐项核对。
4. 定位并读取数据字典、单位/QC 规则、清洗工单的实际内容（不凭文件名猜测）。
5. PDF 材料：`pdftotext -layout` 提取实际文本；表格以 PDF 实际文本/渲染页为准；无文本层时用渲染工具逐页出图核对转录。

### Step 1 原始快照
- 只读复制 `/input` 到 `/app/work/raw_snapshot/`，记录每个文件 sha256（run_manifest 自动记录）。
- 编码判定与分隔符探测由脚本执行并写入日志（见 §3.1）。

### Step 2 编写 CONFIG（字段级规则外置）
1. 先用 `scripts/suggest_config.py <data.csv> --dictionary <dict> --out config_draft.py` 生成草稿（每条规则带"字典 L<行号>: 原文摘录"依据）；再按字典/工单人工核对、补齐、纠错。草稿不得直接当最终配置。
2. 字段配置 schema（完整示例见 `examples/config_example.py`）：
   - `case_id`, `inputs`[{name,path,kind(csv|tsv|txt|xlsx|xls|sqlite|db),encoding,sep,query,sheet}], `missing_codes`, `fields{...}`, `dedupe{...}`, `charts[...]`, `workorder[...]`, `seed`。
   - 字段键：`kind`(id|number|text|date)、`id_field`、`unit`、`qc_min`/`qc_max`、`convert_to{unit,factor}`、`missing_codes`、`missing_types`、`lod_policy`、`date_formats`、`thousands`、`decimal_comma`、`outliers{methods,iqr_k,mad_threshold,decision,basis_authorization,basis}`、`basis`、`note`。
3. 脚本启动时做 schema 校验（未知键警告、缺键/坏值/未知 kind/sqlite 缺 query 等报错并返回退出码 3）。修正所有 errors 后再运行。
4. 字典/工单中的未知项标 `unknown` 写入 uncertainty，禁止猜测。

### Step 3 运行与核查
- 命令：`python scripts/run_cleaning.py <config.py> --workdir /app/work/run --strict`
- 退出码含义：0 成功；2 无可用输入表（已产出 partial 交付物）；3 配置校验失败；4 对账不一致（--strict）。脚本失败最多重试 2 次，仍失败写入 failures 并保留部分产物。
- 运行后检查：run_log.txt 的警告/失败 → report_reconciliation.json（必须 all_match=true）→ quality_issues.csv、outliers.csv、conflicts.csv、dropped.csv、change_log.csv → 核对五类处理覆盖情况。
- 修正后重跑；旧输出自动备份；绝不修改原始快照。

### Step 4 统计与图表
- 仅描述性统计（n、均值、中位数、最小/最大、合计、样本标准差），基于清洗后非缺失有效记录（发生盖帽则用 `__clean`）；每条统计写明假设（样本范围、排除行数、单位、未填补、未推断总体）。
- 图表类型按 `reference/chart_stat_rules.md` 选择；图数据必须来自清洗表；标题注明来源表与行数；图与表数字同源。

### Step 5 交付 `/app/output`
- 按第 4 节清单输出全部产物；最后汇总 result.json（先完成其他产物再汇总）。

### Step 6 自检（可运行命令，结果写入报告与 result.json）
1. 单测：`python -m unittest discover -s tests`（应全绿）。
2. 证据链复验：`python scripts/verify_evidence.py /app/output`（应 all_ok=true）。
3. 复跑一致性：新目录重跑，比较 run_manifest.json 的 `deterministic_artifacts_sha256` 应完全相同（不含 run_manifest/run_log）。
4. 对账：`report_reconciliation.json` 的 all_match=true 且 n_mismatch=0。
5. result.json 含 output_contract 全部字段 + case_id；没有未说明的失败。

## 3. 字段级规则（工单未明确时的兜底默认）

### 3.1 编码与分隔符
- 编码判定顺序：utf-8-sig → utf-8 → gb18030 → big5 → cp1252 → latin-1 → utf-16；取"整文件解码无错误、无替换符"的第一个；全部失败取替换符最少者并记录证据（字节数、错误数、替换符数）。
- 仅在字节证据明确时修复乱码，逐单元格记 change_log；无证据保持原样并标 `encoding_uncertain`。
- 分隔符：`sep:"auto"` 用 csv.Sniffer 探测 `, ; \t |`，失败回退逗号并记录证据；TSV 默认 `\t`。
- 交付统一 UTF-8（CSV 不强制 BOM，run_log 注明）。

### 3.2 缺失值标注（禁止填补）
- 缺失码与四类分型见 `reference/missing_value_codes.md`。未显式配置 `missing_types` 时的语义默认：`<LOD/<LOQ/<DL/BDL/低于检出限` → 低于检出限；`ND/未检出` → 未检测；其余缺失码 → 录入缺失；显式映射优先。
- 数值型上限 `"<0.05"` 即使不在缺失码列表也判为低于检出限，0.05 记入 `<字段>__lod_limit` 与 metrics.lod_values。
- 每处缺失加 `<字段>__missing_type` 列；真值 0 保留为 0；缺失率 = 缺失数/清洗后行数（两位小数%）。
- LOD 替代仅在 `lod_policy={"mode":"half_lod","authorized_by":"<工单定位>"}` 时执行（LOD/2），记 change_log(action=lod_substitute)，missing_type 仍保留；无授权一律保持删失。

### 3.3 数值与格式
- 解析前保留原始字符串（源列不动）；解析值写入 `<字段>__num`，解析失败写 `<字段>__parse_flag`（不猜值）。
- 支持千分位（`thousands`）、小数逗号（`decimal_comma`）、全角数字、科学计数法；用 Decimal 计算，`fmt_dec` 去尾零、不用科学计数法输出。
- 不做无依据的四舍五入；源列保留使换算可逆。

### 3.4 单位换算
- 仅执行字典/工单规定的换算；因子写 rules 与 change_log（逐行）。常见因子见 `reference/unit_conversions.md`，不确定标 `unit_uncertain` 并停止该字段换算。
- 换算列命名 `<字段>__<目标单位>`；用 Decimal 精确计算，并做反向换算验证（`d*factor/factor == d`），结果记 `conversions.roundtrip_ok`。单位不明（unit 为空/unknown）不换算并写入 uncertainty。

### 3.5 重复记录与冲突
- 主键以字典为准；键规范化 flags：`strip`、`casefold`、`fullwidth`(NFKC)、`remove_chars`（如 [" ","-","_"]）、`collapse_space`；可选 `time_field` + `time_window_seconds` 做时间窗聚类。
- 组内保留规则以工单为准；默认 `most_complete`（非缺失字段最多者，并列取先出现），可选 `first`/`last`。
- 组内字段冲突写 `conflicts.csv`：group_key、field、各取值、保留行、保留值、决策、needs_review（非缺失值互相冲突=yes）、依据。数值等价（12.5 vs 12.500）不算冲突。禁止仅按整行字符串完全相等去重。

### 3.6 异常值 / QC（三判据 + 明确决策）
- 判据（可组合，详见 `reference/outlier_rules.md`）：物理上下限（qc_min/qc_max）；Tukey IQR 围栏（默认 k=1.5，线性插值分位）；MAD 修正 z（|0.6745(x−median)/MAD| > 3.5，MAD=0 不启用）。
- 默认决策 `flag`：只加 `flag_<字段>`（`outlier(bounds;iqr;mad)`）与 outliers.csv 行，**保留原值不改写**。
- `drop` / `winsorize` 必须由 `outliers.basis_authorization` 写明工单依据；未授权自动降级为 flag 并写 uncertainty(outlier_decision_downgraded)。drop 行进 dropped.csv(reason=outlier:<字段>)；winsorize 写 `<字段>__winsorized`、`<字段>__clean` 并记 change_log(action=winsorize)。
- outliers.csv 每行含：行 ID、字段、原值、数值、判据方法、判据阈值、决策、理由、依据。

### 3.7 日期与时间
- 详见 `reference/date_rules.md`。显式 `date_formats` 解析 → `<字段>__iso`；多格式结果不同标 `date_ambiguous` 不猜；全部失败标 `date_unparsed`；无时区不补时区；原值列保留；逐行记 change_log。

### 3.8 数据库
- .db/.sqlite：sqlite3 **只读** URI（`file:///...?mode=ro`），查询语句原文写 run_log；导出后按同流程清洗；查询失败记录错误原文（failures），不得重建或补造表。

## 4. 输出物（全部写入 `/app/output`；* 为确定性数据产物）

| 文件 | 内容要求 |
|---|---|
| `cleaned_<表名>.csv` * | UTF-8；行 ID、源列原值、缺失类型列、`__num`/`__iso`/换算/`__clean` 列、flag 列；行序稳定 |
| `rules.csv` * | 字段级规则表：规则号、字段、动作、参数、依据（字典/工单定位）、影响行数 |
| `change_log.csv` * | 行 ID、字段、原值、新值、动作、规则号、依据（逐单元格） |
| `dropped.csv` * | 被去重/剔除行：行 ID、组键、duplicate_of、原因、保留规则、依据 |
| `outliers.csv` * | 异常行：值、判据、方法、决策、理由、依据 |
| `conflicts.csv` * | 重复组内冲突字段：各取值、保留行/值、决策、needs_review、依据 |
| `quality_issues.csv` * | 字段级问题清单：issue_type、count、rate_pct、action、basis |
| `quality_report.md` * | 总览/字段级问题清单/统计假设/图表/失败与不确定性；内嵌 `<<<REPORT_METRICS_JSON>>>` 机器可读指标块 |
| `report_metrics.json` * | 全部指标（与报告内嵌块同源） |
| `report_reconciliation.json` * | 重读清洗表重算的逐项对账结果（all_match、checks、mismatches） |
| `charts/*.png` * | 案例要求的图；标题注明来源表与行数；PNG 元数据固定以保证确定性 |
| `scripts/*.py` * | 实际运行的脚本副本 |
| `evidence_manifest.json` * | 输入/产物 sha256 证据链（`scripts/verify_evidence.py` 可复验） |
| `result.json` * | case_id + output_contract 全字段 + skill_version + status + sources + uncertainty + change_records + failures |
| `run_manifest.json` | 易变元数据：created_at、耗时、命令、版本、seed、工单、确定性产物哈希表 |
| `run_log.txt` | 会话日志：编码证据、警告、错误原文、workorder |

- 要求可编辑文档（xlsx/docx/pptx）时，同时导出渲染后的 PDF/PNG 预览供检查。
- 主观判断与待确认项：套用 `templates/uncertainty_register.csv` 逐条登记（decision_id、问题、选定答案、参考答案、来源定位（文件+节+引文）、可接受范围、不确定性、是否需人工确认），并汇总进 `result.json` 的 uncertainty 列表。
- 部分完成也必须交付：status=partial 并写明限制、失败原文与已完成的产物。

## 5. 异常处理矩阵

| 情形 | 处置 |
|---|---|
| 空表 / 全列缺失 | 产出空/全缺失清洗表与说明性报告；rate 100%；status=partial 并写原因；不编造数据 |
| 编码无法判定 | 保留原始字节文件；按替换符最少方案试读；标 encoding_uncertain |
| 单位不明/未知 | 停止该字段换算，标 unit_uncertain 写入 uncertainty |
| 主键冲突（键非唯一且字典未说明） | 按配置的 keep 规则分组保留并写 conflicts.csv；needs_review=yes 标待人工确认 |
| 异常值决策未授权 | 降级为 flag，写 uncertainty(outlier_decision_downgraded) |
| 配置错误（缺键/坏值） | 校验报错并退出码 3，不带着错误配置运行 |
| 对账不一致 | 报告 mismatch，`--strict` 退出码 4；不得宣称一致 |
| 文件损坏/不可读/不存在 | 记录错误原文，跳过该文件进 failures；继续处理其余材料 |
| PDF 无文本层 | 渲染逐页出图核对转录；无法可靠转录标待人工确认 |
| 查询/工具失败 | 记录命令与错误原文，不重试超过 2 次；计入 failures |
| 权限不足 | 停止写该路径，报告所需权限，不绕行 |

## 6. 预算纪律（64 次模型请求 / 900 秒 / 每响应 16384 tokens）

- 全部计算交给脚本；禁止逐行把大文件读进上下文；只读文件头与关键段落。
- 每案例目标 ≤8 次模型请求：盘点 1、写/核 CONFIG 1–2、运行 1、核查修正 ≤3、交付 1、自检 1。
- 尽早落盘中间产物与初版 result.json，随后增量完善，防止超时丢分。

## 7. 配套资源与命令

- `scripts/run_cleaning.py`：配置驱动流水线（缺失分型/LOD、数值解析、可逆换算、日期 ISO 化、近似主键去重+冲突、IQR/MAD/边界异常诊断与决策、统计、图表、报告、真对账、证据清单）。
- `scripts/suggest_config.py`：按数据字典推断字段级规则（带行号依据）的 CONFIG 草稿生成器。
- `scripts/verify_evidence.py`：复验 evidence_manifest.json 的证据链。
- `benchmark/run_benchmark.py` + `benchmark/baseline_naive.py`：合成故障集上朴素基线 vs Skill 的公平对照（输出 benchmark/report.md）。
- `tests/`：`python -m unittest discover -s tests`（含金标准 tests/gold/）。
- `reference/`：`missing_value_codes.md`、`unit_conversions.md`、`outlier_rules.md`、`date_rules.md`、`encoding_repair.md`、`chart_stat_rules.md`。
- `templates/`：`quality_report.md`、`result.json`、`uncertainty_register.csv`、`data_dictionary_template.md`。
- `examples/`：`synthetic_dirty.csv`（合成故障示意）、`synthetic_dictionary.md`、`config_example.py`、`example_invocation.md`（非正式案例答案）。
