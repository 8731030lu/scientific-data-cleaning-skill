# scientific-data-cleaning（科研数据清洗 Skill）

Agentic Science Playground 题目「科研数据清洗与处理」（challenge-a0e888fa）的提交作品。

## 目录

- `SKILL.md` — 核心交付物：可被 Agent 加载的科研数据清洗协议（缺失值、异常值、重复记录、格式与单位转换、数据质量报告）。
- `SUBMISSION.md` — 提交说明（好任务 / 好作品 / 好效果）。
- `scripts/run_cleaning.py` — 配置驱动的清洗流水线（缺失标注 → 数值解析与单位换算 → 主键规范化去重 → QC 标记 → 统计 → 图表 → 质量报告 → 报告-表格自动对账）。本地对合成示例实测通过。
- `reference/` — 缺失值编码、单位换算因子、编码修复规程、统计口径与图表选择速查。
- `templates/` — `result.json` 与质量报告模板。
- `examples/` — 最小调用示例（合成数据，仅示意，非正式案例答案）。
- `GITHUB_URL.txt` — 本题要求的公开作品链接文件。

## 设计要点

六条总原则：字典与工单优先；不推断、不填补（缺失只标注四类：录入缺失/未检测/低于检出限/真值 0）；有改动必有记录（change_log 逐单元格留痕）；报告数字单一事实来源（由脚本从清洗表计算）；可复跑（原始快照 + 输入哈希 + 脚本 + 日志）；诚实失败（不静默、不伪造、保留部分成果）。

适用：结构化科研表格清洗（CSV/TSV/Excel/SQLite/PDF 表格转录）。不适用：原始实验数据再分析、统计建模与假设检验、总体参数推断、缺失填补（工单明确要求除外）。

## 运行

```bash
python scripts/run_cleaning.py examples/config_example.py --workdir examples/work
```

依赖 Python 3.9+ 与 pandas；图表需要 matplotlib（缺失时跳过并记录）。
