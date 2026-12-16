# scientific-data-cleaning（科研数据清洗 Skill）v2.0

Agentic Science Playground 题目「科研数据清洗与处理」（challenge-a0e888fa）的提交作品。
公开仓库：https://github.com/8731030lu/scientific-data-cleaning-skill

## 目录

- `SKILL.md` — 核心交付物：可被 Agent 加载的科研数据清洗协议 v2.0（缺失值与低检出限、异常值三判据与决策、重复与冲突、日期、单位可逆换算、质量报告真对账、可复跑证据链）。
- `SUBMISSION.md` — 提交说明（好任务 / 好作品 / 好效果）。
- `GITHUB_URL.txt` — 公开作品链接（第一行仓库，第二行作品主文件 `SKILL.md`）。
- `scripts/run_cleaning.py` — 配置驱动清洗流水线 v2.0（真对账、确定性重跑、日期、IQR/MAD 异常诊断、重复冲突、配置校验、证据清单）。
- `scripts/suggest_config.py` — 按数据字典推断字段级规则的 CONFIG 草稿生成器（带行号依据）。
- `scripts/verify_evidence.py` — 复验 `evidence_manifest.json` 证据链。
- `benchmark/` — 合成故障集上「朴素基线 vs Skill」公平对照（`run_benchmark.py` → `report.md`，标注为合成对照，非官方评分）。
- `tests/` — 25 项 unittest 与金标准回归（`tests/gold/`）。
- `reference/` — 缺失码、单位换算、异常值规则、日期规则、编码修复、统计与图表规则速查。
- `templates/` — 质量报告、result.json、不确定性登记表、数据字典模板。
- `examples/` — 最小调用示例：合成脏数据、合成字典、配置与调用说明（仅示意，非正式案例答案）。

## 快速开始

```bash
python scripts/run_cleaning.py examples/config_example.py --workdir examples/work --strict
python -m unittest discover -s tests
python benchmark/run_benchmark.py
python scripts/suggest_config.py examples/synthetic_dirty.csv --dictionary examples/synthetic_dictionary.md
```

依赖：Python 3.9+、pandas；图表需 matplotlib（缺失时跳过并记录）。版本记录见 `requirements.txt` 与运行时 `run_manifest.json`。

## 设计要点（六条总原则）

字典与工单优先；不推断、不填补（缺失四类分型：录入缺失/未检测/低于检出限/真值 0）；有改动必有记录（change_log/outliers/dropped/conflicts 逐项留痕）；单一事实来源 + 真对账（重读清洗表重算并比对报告内嵌指标）；可复跑（数据产物不含时间戳、重跑逐字节一致，易变元数据隔离到 run_manifest.json）；诚实失败（status=partial、保留部分成果、不静默）。

适用：结构化科研表格清洗（CSV/TSV/Excel/SQLite/PDF 表格转录）。不适用：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失填补（工单明确要求除外）。

## 本地验证（v2.0，未在平台提交新 attempt）

- `python -m unittest discover -s tests`：25 项全部通过（覆盖缺失分型、LOD、数值解析、单位可逆、近似去重与冲突、异常三判据与三种决策、日期歧义、配置校验、空表/全缺失、坏文件、未知单位、SQLite 只读、分隔符探测、确定性重跑、对账防篡改、金标准）。
- `benchmark/report.md`（合成数据对照，数字由脚本运行时计算）：Skill 输出 9/9 正确行、缺失 3/3 正确、重复移除 3/3、异常标记 2/2、单位换算 6/6、报告一致 True、重跑一致 True；朴素基线分别为 11 行、0/3、1/3、0/2、0/6、False。合成对照不代表平台官方评分。
