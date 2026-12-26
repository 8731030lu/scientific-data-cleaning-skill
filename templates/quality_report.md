# 数据质量报告 — <case_id>（模板）

> Skill 版本: 3.2.0。本报告全部数字由清洗脚本从清洗表计算生成，未手写；
> 报告内嵌 `<<<REPORT_METRICS_JSON>>>` 机器可读指标块，由 reconcile 重读清洗表重算核对。

## 1. 总览
- 输入行数 / 输出行数 / 缺失单元格 / 解析失败 / 异常标记 / 去重移除行 / 冲突字段数 / 文本修复单元格 / 跨表冲突字段数 / 单元格改动数

## 2. 表 <表名>：字段级问题清单
| 字段 | 缺失条数 | 缺失率% | 缺失类型分布 | 解析失败 | 异常标记 | 换算 | 处理动作 |
|---|---|---|---|---|---|---|---|

- 缺失类型分布：录入缺失 / 未检测 / 低于检出限（三者之和 = 缺失条数；真值 0 不在其中）
- 换算列示例：mg/L->μg/mL n=.. rt=True（rt 为反向换算验证）

## 3. 重复与冲突
- 重复组数、去重移除行数、保留规则（主键、规范化、keep）、依据定位
- 组内冲突字段（conflicts.csv）：字段、不同取值、保留行、needs_review

## 4. 异常值决策
- 每字段：判据（bounds/iqr/mad）、决策（flag/drop/winsorize）、理由与授权依据（outliers.csv）

## 5. 日期与格式转换
- 日期：parsed / ambiguous / unparsed 条数；歧义与失败逐行在 change_log

## 6. 描述性统计（仅清洗后非缺失记录；不推断总体）
- 统计假设：样本范围、排除记录、单位、未填补、盖帽后使用 __clean

## 7. 图表
- 每张图：文件、类型、数据来源、行数、选择理由

## 8. 跨表主键对齐（当配置 cross_table 时）
- 对齐键、唯一键数、多表出现/单表出现键数、字段级 match/mismatch/partial_missing、单位统一记录
- 冲突明细 cross_table_conflicts.csv、合并主表 merged_master.csv

## 9. 失败、警告与不确定性
- failures / config warnings / uncertainty（unit_uncertain、outlier_decision_downgraded、encoding_uncertain、output_contract.unresolved 等）

## 10. 报告-表格一致性自检
- report_reconciliation.json：all_match=true、n_checks、n_mismatch=0
