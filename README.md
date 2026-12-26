# scientific-data-cleaning（科研数据清洗 Skill）v3.2.1

Agentic Science Playground 题目「科研数据清洗与处理」（challenge-a0e888fa）的提交作品。
公开仓库：https://github.com/8731030lu/scientific-data-cleaning-skill

## 目录

- `SKILL.md` — 核心交付物：可被 Agent 加载的科研数据清洗协议 v3.2.1（编码/乱码修复、缺失分型与自定义缺失码、数值与单位别名/量纲换算、日期、近似去重与冲突、异常三判据与工单决策、跨表主键对齐与显式优先级、多 sheet XLSX 逐表读取、工单交付文件/TSV/XLSX/嵌套路径/语义列视图、报告真对账、output_contract 自动核对、可复跑证据链）。
- `SUBMISSION.md` — 提交说明（好任务 / 好作品 / 好效果）。
- `GITHUB_URL.txt` — 公开作品链接（第一行仓库，第二行作品主文件 `SKILL.md`）。
- `scripts/run_cleaning.py` — 主流水线 v3.2（`--auto` 一键模式 / 人工 CONFIG；跨表、逐表覆盖、契约自动填充、工单输出别名/格式转换、真对账、证据清单）。
- `scripts/units.py` — 单位别名归一化与多量纲换算倍率（标准库）。
- `scripts/workorder_spec.py` — 工单指定交付文件名/列清单解析与别名生成（标准库）。
- `scripts/suggest_config.py` — 按数据字典推断字段规则；`--case-dir` 自动扫描 case 目录生成完整 CONFIG（多 sheet XLSX 逐 sheet 建表）。
- `scripts/minimal_run.py` — 纯标准库回退流水线（CSV/TSV/SQLite，无 pandas 环境使用）。
- `scripts/verify_evidence.py` — 复验 `evidence_manifest.json` 证据链。
- `benchmark/` — 合成故障集上「朴素基线 vs Skill」公平对照（`run_benchmark.py` → `report.md`，标注为合成对照，非官方评分）。
- `tests/` — 42 项 unittest 与金标准回归（`tests/gold/`）。
- `reference/` — 缺失码、单位换算与别名、异常值规则、日期规则、编码/乱码修复规程、统计与图表规则。
- `templates/` — 质量报告、result.json、不确定性登记表、数据字典模板。
- `examples/` — 合成脏数据、合成字典、配置、调用说明与 `sample_output/`（格式参照，非正式案例答案）。
- `ci/github-actions-tests.yml` — GitHub Actions 工作流模板（启用时复制到 `.github/workflows/`；因当前推送 token 无 `workflow` scope 暂放 ci/）。

## 快速开始

```bash
# 一键模式（自动扫描 case 目录：case.json / 字典 / 工单 / 数据表）
python scripts/run_cleaning.py --auto /input --workdir /app/work/run --out /app/output --strict

# 人工配置示例
python scripts/run_cleaning.py examples/config_example.py --workdir examples/work --strict

# 工具与验证
python scripts/suggest_config.py --case-dir /input --out /tmp/auto_config.json
python scripts/verify_evidence.py examples/work/out
python -m unittest discover -s tests
python benchmark/run_benchmark.py
```

依赖：Python 3.10+ 语法兼容；完整固定依赖栈（pandas 3.1.2/numpy 2.5.3/matplotlib 3.11.2）需 Python 3.12+（XLSX 需 openpyxl）；图表需 matplotlib（缺失时跳过并记录）。无 pandas 时 `--auto` 自动回退 `minimal_run.py`（纯标准库）。版本记录见 `requirements.txt` 与运行时 `run_manifest.json`。

## 设计要点（核心十条）

工单/字典/契约优先；不推断总体、不填补缺失或无效源值（四类缺失分型）；有改动必有记录（change_log/outliers/dropped/conflicts 逐项留痕，文本修复原值存 `<字段>__raw`）；编码故障双层修复（文件级 + 单元格级乱码）与零宽/NBSP 清理；数值/单位可逆（别名归一 + Decimal + roundtrip）；主键规范化近似去重与冲突表；异常三判据（bounds+IQR+MAD）默认只标记、剔除/盖帽须工单授权；日期 ISO 化、歧义不猜；跨表主键对齐（多表单位统一、一致性报告、合并主表）；单一事实来源 + 真对账 + 确定性重跑 + 契约自动核对 + 诚实失败。

适用：结构化科研表格清洗（CSV/TSV/Excel/SQLite/PDF 表格转录）。不适用：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失填补（工单明确要求除外）。

## 本地验证（v3.2.1 本地准备中；平台最佳为 v3.1.0 的 77 分 / attempt 181032）

- `python -m unittest discover -s tests`：42 项全部通过（原 26 项 + v3 14 项 + v3.2 新增 2 项：工单 TSV/XLSX/嵌套路径/中文语义列别名/自定义缺失码与标准库回退；工单异常删除/去重保留最后/跨表优先级规则与跨表对齐；v3.2.1 在既有 2 项中扩展多行项目符号列清单、单句单表优先级与 `minimal_run.py -S` 优先级一致性断言）。
- v3.2 规则与可移植性：自定义缺失码动态提取；工单异常值 `drop/winsorize` 与 `basis_authorization`、去重 `keep=first/last`、跨表优先级；单位新增时间/流速/计数浓度量纲；`.xls` 通过 `xlrd` 可选依赖；跨平台黄金哈希（CRLF→LF 归一）；GitHub Actions（Ubuntu Python 3.12/3.13 双矩阵）已启用，v3.2.0 run 51953006333、51952999889 双矩阵 success，v3.2.1 变更后同一工作流亦会运行。
- `benchmark/report.md`（合成 12 行、7 类故障对照，数字由脚本运行时计算）：Skill 输出 9 行、缺失正确 3/3、重复移除 3/3、异常标记 2/2、换算正确 6/6、乱码/空白修复 3 格、报告一致 True、重跑一致 True；朴素基线分别为 11 行、0/3、1/3、0/2、0/6、0 格、False。合成对照不代表平台官方评分。
- 合成多表案例（`tests/test_v3.py`）：table_a（mg/L）与 table_b（ng/mL）共 7 个唯一键、4 个跨表键；table_b 自动换算 ng/mL→mg/L（factor 0.001）；conc 字段 match 2 / mismatch 1（S-02 0.8 vs 0.9 写入冲突表）；`output_contract` 9 字段 present 2 + auto_filled 6 + unresolved 1（未知字段不臆造）；标准库回退同样通过严格对账。
