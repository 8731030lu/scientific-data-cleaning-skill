# 日期与时间处理规则

## 原则
- 原值列保留，不改写；解析结果写入 `<字段>__iso`（ISO 8601），状态写入 `<字段>__date_flag`。
- 格式集合由 `fields.<字段>.date_formats` 显式给出；未给出时用脚本默认集合
  （`%Y-%m-%d`、`%Y/%m/%d`、`%Y.%m.%d`、`%Y%m%d`、`%Y-%m-%d %H:%M:%S`、`%Y-%m-%dT%H:%M:%S`、
  `%Y/%m/%d %H:%M:%S`、`%d/%m/%Y`、`%m/%d/%Y`、`%d-%m-%Y`、`%m-%d-%Y`）。
- 支持 ISO 8601 带时区（`+08:00`/`Z`）解析并保留偏移；**无时区信息不擅自附加时区**。
- 所有格式解析出同一结果 → 写入 ISO；多个格式解析出不同结果 → 标 `date_ambiguous:<候选>`，
  保持原值不猜；全部失败 → 标 `date_unparsed`。

## 歧义示例
- `01/02/2003` 同时匹配 `%d/%m/%Y`（2003-02-01）与 `%m/%d/%Y`（2003-01-02）→ 标 `date_ambiguous`，不得任选其一。
- `2023/1/6` 只有 `%Y/%m/%d` 可解析 → `2023-01-06T00:00:00`。

## 报告
- `report_metrics.json` 的 `fields.<字段>.date` 记录 `parsed / ambiguous / unparsed` 条数；
  所有歧义与失败逐行记入 change_log，并在质量报告与 result.json 的 uncertainty 中说明。
