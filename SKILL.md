---
name: weekly-skill
description: >
  Use when the task is scientific data cleaning and processing (科研数据清洗与处理): reading a data
  dictionary and cleaning workorder, then repairing encoding/storage faults, marking missing values,
  deduplicating records, unit and format conversion, outlier flagging, and delivering a cleaned table
  plus a field-level quality report whose numbers are provably consistent with the data. Covers
  CSV/TSV/Excel/SQLite/PDF table inputs. Never impute missing values or infer population statistics
  unless the workorder explicitly requires it.
---

# 科研数据清洗协议（Scientific Data Cleaning）

本文件是一套**可执行协议**，不是背景知识。你（执行 Agent）看到本协议后，对当前科研数据清洗任务必须按本协议执行；本协议与任务描述冲突时，以输入材料中的**数据字典与清洗工单**为准，其次才是本协议。

运行时本 Skill 的配套资源与 SKILL.md 位于同一目录（如 `/skills/weekly-skill/`）。若能访问，优先使用；若目录不可见或文件缺失，按第 3 节内联规则自行实现，协议效力不受影响。

## 0. 适用与不适用

- **适用**：清洗/修复科研表格数据（CSV/TSV/Excel/SQLite/PDF 中的表格），材料含数据字典、单位/QC 规则或清洗工单。
- **不适用**：原始实验数据的再分析、统计建模与假设检验、总体参数推断、缺失值填补（除工单明确要求）、论文写作。
- **核心场景提示**：本题案例是"已发表聚合表转录 + 注入的存储/编码故障 + 字典 + 逐指标单位/QC 规则 + 明确清洗工单"。目标是**忠实恢复**来源表数值并交付可复核证据，不是重新分析实验。

## 1. 六条总原则（每条都影响评分）

1. **字典与工单优先**：字段语义、单位、主键、QC 边界一律以数据字典与清洗工单为准；工单步骤顺序即执行顺序。字典与工单冲突时，在规则表中记录冲突并写明选择理由。
2. **不推断、不填补**：缺失值与无效源值保持缺失并标注类型；禁止均值/中位数/回归填补；禁止对聚合表推断总体统计量；「未检测」「低于检出限」「真值 0」「录入缺失」四类严格区分，绝不混同。
3. **有改动必有记录**：每个单元格级改动写入 change_log（行 ID、字段、原值、新值、动作、规则号、依据定位）。
4. **单一事实来源**：质量报告中的一切数字由脚本从清洗表计算生成，禁止手写数字。
5. **可复跑**：原始快照 + 脚本 + 规则表 + 日志（输入 sha256、包版本、随机种子、各步耗时）；在新目录重跑输出一致。
6. **诚实失败**：失败如实记录、保留部分成果、绝不伪造数据或工具输出。

## 2. 标准执行流程（每步有产出；预算纪律见第 6 节）

### Step 0 盘点（尽量 1 个请求完成）
1. 递归列出 `/input` 全部文件（含隐藏文件），记录路径与字节数。
2. 全文读取 `/input/case.json` 与 `/input/task.md`。
3. 从 case.json 提取：`case_id`、材料清单、`output_contract`（若存在）。最终 result.json 必须包含 output_contract 的**全部字段**，逐项核对，不得遗漏。
4. 定位数据字典（dictionary）、单位/QC 规则、清洗工单（workorder）。读取这些实际文件的内容，不依据文件名猜测。
5. PDF 材料：用 pdftotext（`pdftotext -layout`）提取实际文本；表格内容以 PDF 实际文本/渲染页为准，不信任"预提取答案层"。PDF 无文本层时用渲染工具逐页出图核对转录。

### Step 1 原始快照
- 把 `/input` 只读复制到 `/app/work/raw_snapshot/`，记录每个文件 sha256 到 run_log。
- 对每个文本文件做编码判定（见 §3.1），证据写入 run_log。

### Step 2 编写配置与脚本
- 若有配套脚本 `scripts/run_cleaning.py`：以它为骨架，按字典逐字段写 CONFIG（schema 见 `examples/config_example.py`）；工单步骤逐条映射；未知项标 `unknown` 并写入报告，禁止猜测。
- 若脚本不可用：按 §3 规则自行编写，仍然必须产出 §4 的全部交付物。
- 检查 CONFIG 与工单一致性：字段齐全、单位、主键、QC 边界逐一对应。

### Step 3 运行与核查
- 运行脚本，检查退出码与 run_log 的警告/错误；脚本失败不重试超过 2 次，失败原因写入 failures。
- 核对质量报告五类处理（缺失值、异常值、重复记录、格式转换、质量报告）是否全部覆盖、数字与清洗表一致。
- 修正后重跑；旧输出自动备份；绝不修改原始快照。

### Step 4 统计与图表
- 仅描述性统计，基于清洗后的非缺失记录；每条统计写明假设（样本范围、单位、排除记录、未填补）。
- 图表类型按 `reference/chart_stat_rules.md` 选择；图数据必须来自清洗表；标题注明来源表与行数。

### Step 5 交付 `/app/output`
- 按 §4 清单输出全部产物；最后写 result.json（先完成其他产物再汇总）。

### Step 6 自检（结果写入 quality_report 末尾与 result.json）
1. 复跑一致性：新目录重跑，输出 sha256 一致。
2. 报告-表格对账：报告每个数字都能在清洗表/dropped/change_log 中重算（脚本自动断言，见 report_reconciliation.json）。
3. result.json 含 output_contract 全部字段 + case_id。
4. 失败清单：没有未说明的失败。

## 3. 字段级规则（工单未明确时的兜底默认）

### 3.1 编码修复
- 判定顺序：utf-8-sig → utf-8 → gb18030 → big5 → cp1252 → latin-1 → utf-16。先取"整文件解码无错误、无替换符"的第一个；全部失败取替换符最少者并记录证据（字节数、错误数、替换符位置）。
- 仅在字节证据明确时修复乱码（例如 GBK 字节被 UTF-8 解码成 `�`；或 UTF-8 中文被 latin-1 解码成 `ä¸...` 形态），逐单元格记 change_log；无证据保持原样并标 `encoding_uncertain`。
- 交付格式统一 UTF-8（CSV 不强制 BOM，run_log 注明）。

### 3.2 缺失值标注（禁止填补）
- 规范化映射（详见 `reference/missing_value_codes.md`）：空串/纯空白、`-999` 类哨兵、`NA/N/A/null/None/#N/A`、`ND/未检出`、`<LOD/<LOQ`（低于检出/定量限）等。**每个字段的哨兵集以字典为准**：字典说 `-999` 是真实值时按字典。
- 每处缺失加 `__missing_type` 标注列：录入缺失 / 未检测 / 低于检出限 / 其他；真值 0 保留为 0。
- 缺失率、条数进质量报告；**不填补**。

### 3.3 数值与格式
- 解析前保留原始字符串（raw 保留在源列，解析值另存 `__num` 列）；千分位、全角数字、科学计数法按字典统一解析。
- 解析失败不猜值：保留原值，加 `__parse_flag`，进报告与 change_log。
- 精度：单位换算用 Decimal 计算，输出保留换算后全部有效位；不做无依据的四舍五入；不把日期转成无格式文本。

### 3.4 单位换算
- 仅执行字典/工单规定的换算；因子写入 rules 与 change_log（逐行记录）。
- 常见因子查 `reference/unit_conversions.md`（如 1 mg/L = 1 μg/mL，1 g/L = 1000 mg/L）；因子不确定时标 `unit_uncertain` 并停止该字段换算，报告说明。
- 换算同时保留原值与原单位（源列不动 + 新增 `<字段>__<目标单位>` 列），保证可逆。

### 3.5 重复记录
- 主键以字典为准（样品编号、时间戳、批次、受试者标识等）；先做键规范化（去首尾空白、大小写按字典、全角→半角），再按规范化键分组。
- 组内保留规则以工单为准；默认：非缺失字段最多的行保留，并列取先出现者；其余行标记 `duplicate_of=<保留行ID>` 并移入 dropped.csv。
- 禁止仅按整行字符串完全相等去重；近似重复必须落组并说明依据。

### 3.6 异常值与 QC
- 应用字典的物理上下限与单位 QC 规则；违规值**不删除、不改写**，加 `flag_<字段>` 列（out_of_range/unit_inconsistent/…）并在报告中列出（行号、值、判定依据）。
- 是否剔除由工单决定；被剔除行保留在 dropped.csv，主表不静默删除。

### 3.7 日期与时间
- 保留原始字符串；仅按字典规定解析与转换；无时区信息不擅自附加时区；歧义格式（如 01/02/03）标记待确认，不猜。

### 3.8 数据库
- 材料含 .db/.sqlite：用 sqlite3 **只读**连接（`file:<path>?mode=ro`），查询语句原文写入 run_log；导出为 CSV 后再走清洗流程；连接或查询失败记录错误原文，不得重建或补造表。

## 4. 输出物（全部写入 `/app/output`）

| 文件 | 内容要求 |
|---|---|
| `cleaned_<表名>.csv` | UTF-8；含行 ID 列、缺失类型列、解析/QC flag 列、原值与单位列；行序稳定 |
| `dropped.csv` | 被去重/剔除的行：行 ID、组键、duplicate_of、原因、保留规则 |
| `rules.csv` | 字段级规则表：规则号、字段、动作、参数、依据（字典/工单原文定位）、影响行数 |
| `change_log.csv` | 行 ID、字段、原值、新值、动作、规则号、依据 |
| `quality_report.md` | 字段级问题清单（缺失率、异常条数、重复组数、转换记录数、处理动作与影响范围）；**全部数字由脚本计算**；末尾附「报告-表格一致性自检」 |
| `charts/*.png` | 案例要求的图；标题注明来源与行数 |
| `scripts/*.py` | 实际运行的最终脚本 |
| `run_log.txt` | python/包版本、随机种子、输入 sha256、各步耗时、全部警告与错误原文 |
| `report_reconciliation.json` | 报告-表格对账自动断言结果 |
| `result.json` | case_id + output_contract 全部字段 + status + sources + uncertainty + change_records + failures |

- 要求可编辑文档（xlsx/docx/pptx）时，同时导出渲染后的 PDF/PNG 预览供检查。
- 部分完成也必须交付：status=partial 并写明限制与原因。

## 5. 异常处理矩阵

| 情形 | 处置 |
|---|---|
| 空表 / 全列缺失 | 产出空清洗表 + 说明性报告；status=partial 并写明原因；不编造数据 |
| 编码无法判定 | 保留原始字节文件；按"替换符最少"方案试读；报告标 encoding_uncertain |
| 单位不明 | 停止该字段换算，标 unit_uncertain，写入 uncertainty 列表 |
| 主键冲突（键非唯一且字典未说明） | 不擅自合并；报告冲突组，标待人工确认 |
| 文件损坏/不可读 | 记录错误原文，跳过该文件并写入 failures；继续处理其余材料 |
| PDF 无文本层 | 用渲染工具逐页出图核对转录；无法可靠转录时标待人工确认 |
| 查询/工具失败 | 记录命令与错误原文，不重试超过 2 次；失败计入 failures |
| 权限不足 | 停止写该路径，报告所需权限，不绕行 |

## 6. 预算纪律（64 次模型请求 / 900 秒 / 每响应 16384 tokens）

- 全部计算交给脚本完成；禁止逐行把大文件读进上下文；只读文件头与关键段落。
- 每个案例目标 ≤8 次模型请求：盘点 1、写配置脚本 1、运行 1、核查修正 ≤3、交付 1、自检 1。
- 尽早在 /app/work 落盘中间产物；尽早写出初版 result.json，随后增量完善，防止超时丢分。

## 7. 配套资源与示例

- `scripts/run_cleaning.py`：配置驱动的流水线骨架（缺失标注/数值解析/单位换算/去重/QC 标记/报告生成/对账断言）。
- `reference/missing_value_codes.md`、`reference/unit_conversions.md`、`reference/encoding_repair.md`、`reference/chart_stat_rules.md`：默认规则速查。
- `templates/result.json`、`templates/quality_report.md`：产出物模板。
- `examples/`：最小调用示例（合成数据，仅示意，不是正式案例答案）。
