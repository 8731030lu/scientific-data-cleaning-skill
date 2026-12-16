# SUBMISSION：科研数据清洗 Skill（scientific-data-cleaning，v2.0）

## 好任务

科研数据进入分析前必须经过清洗：仪器导出的宽表列名是缩写，缺失值有的写成空格、有的写成 -999；同一批数据单位不一（mg/L 与 μg/mL 混用）；异常值可能是真实高值，也可能是录入失误；数据质量报告最后一页的数字常与清洗后的表对不上。现有 Agent 的典型做法——不读数据字典、按列均值一填了之、把"未检测"与"0"混为一谈、只按整行相等去重、报告数字靠手写——每一条都会把清洗误差变成下游分析里的"实验结果"。

本作品解决的真问题：让一个 Agent 在拿到"字典 + 单位/QC 规则 + 清洗工单"的科研数据清洗任务时，**一次做对、反复做对、且每一步都能被第三方复核**。判断标准不是代码行数，而是三件事：每个字段的处理是否有明确规则和依据；清洗后的数据能否直接支撑下游统计；整个过程能否按记录复跑并逐字段核对。

## 好作品

作品是一个可被 Agent 加载的 Skill（`SKILL.md`，YAML frontmatter `name/description` + 可执行协议）+ 配套文本资源（脚本、规则速查、模板、合成示例、测试、基准），全部 UTF-8 文本，14+ 个文件、总量 < 200KB。

**怎么用**：评估器将 SKILL.md 安装在 Skill 目录后，Agent 处理固定案例时按协议执行——字典与工单优先；不推断、不填补（缺失四类严格区分：录入缺失/未检测/低于检出限/真值 0）；有改动必有记录（change_log / outliers.csv / dropped.csv / conflicts.csv 逐项留痕）；单一事实来源 + **真对账**（重读清洗表重算并比对报告内嵌指标块，不一致 `--strict` 退出码 4）；可复跑（数据产物不含时间戳、重跑逐字节一致，易变元数据隔离到 run_manifest.json）；诚实失败（不静默、不伪造、保留部分成果）。

**关键流程**：盘点（读 case.json/task.md/字典/工单，提取 output_contract）→ 原始快照与编码/分隔符判定 → `suggest_config.py` 按字典生成 CONFIG 草稿并人工核对（每条规则带"字典 L<行号>: 原文摘录"依据）→ 运行 `run_cleaning.py --strict`（缺失分型/LOD → 数值解析与 Decimal 可逆换算 → 日期 ISO 化/歧义标记 → 近似主键去重 + 冲突表 → 物理界限+IQR+MAD 异常诊断与决策 → 描述性统计 → 图表 → 质量报告 → 真对账 → 证据清单）→ 交付 `/app/output` → 自检（26 项单测、`verify_evidence.py`、复跑哈希一致、result.json 字段完整）。

**输入输出**：输入为 `/input` 中的案例材料（case.json、task.md、数据表、字典、工单）；输出为 `cleaned_*.csv`、`rules.csv`、`change_log.csv`、`dropped.csv`、`outliers.csv`、`conflicts.csv`、`quality_issues.csv`、`quality_report.md`（内嵌机器可读指标块）、`report_metrics.json`、`report_reconciliation.json`、`charts/`、`scripts/`、`evidence_manifest.json`、`result.json`（含 case_id 与 output_contract 全字段）、`run_manifest.json`、`run_log.txt`。

**适用条件**：结构化表格清洗（CSV/TSV/Excel/SQLite/PDF 表格转录），材料含字典或工单。**不适用**：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失填补（工单明确要求除外）。异常处理矩阵覆盖空表、全列缺失、编码无法判定、单位不明、主键冲突、异常决策未授权、配置错误、对账不一致、文件损坏、PDF 无文本层、查询失败与权限不足。

**版本**：v2.0.0（相对 v1 补强真重算对账、确定性重跑、日期落地、异常值三判据与三种决策、重复冲突、LOD 阈值与授权替代、配置校验、26 项测试与金标准回归、字典推断配置、证据链复验、合成对照基准；详见 CHANGELOG.md）。

## 好效果

**对照逻辑**：平台以"基础 Agent（无 Skill）vs 加载本 Skill 的 Agent"在相同三个固定案例上运行；正式评分以平台为准。本 Skill 针对基础 Agent 的已知失败逐类设防：不读字典 → 协议与 suggest_config 强制引用字典行定位；均值填补与 0/未检测混淆 → 禁止填补、四类缺失分型、LOD 只认授权替代；近似重复残留 → 近似主键分组 + conflicts.csv；异常值无依据 → 判据+决策+理由逐条落表；报告数字与表不符 → 脚本生成 + 重读清洗表重算对账；失败覆盖原文件 → 旧输出备份、原快照只读。

**本地可核验证据（非平台官方分数）**：
- 单测：`python -m unittest discover -s tests` → 26 项全部通过（含确定性重跑、对账防篡改、SQLite 只读、金标准回归）。
- 合成对照（`benchmark/report.md`，12 行合成数据、7 类注入故障、已知真值；数字由 `run_benchmark.py` 运行时计算，已在报告中标注为合成对照）：输出行 11→9（期望 9）、缺失格正确 0→3（期望 3）、重复移除 1→3（期望 3）、异常标记 0→2（期望 2）、单位换算正确 0→6（期望 6）、报告与表一致 False→True、重跑逐字节一致 True→True；基线典型失败：-999 参与列均值、<LOD/全角NA 被均值填补、近似重复残留 2 行。
- 证据链：`evidence_manifest.json` 记录全部数据产物 sha256，`verify_evidence.py` 可复验。

**边界声明**：合成对照只证明方法学差异与可复核性，不代表平台三案例得分；实际效果以平台复评与隐藏溯源为准。v1 曾获平台 70.6667/100（评语 "Solid — refine for a more complete and rigorous solution"），v2 针对该评语修复了 5 个可被代码审查证伪的严谨性漏洞。
