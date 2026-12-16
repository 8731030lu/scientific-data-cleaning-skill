# 异常值判定与决策规则（默认规则；逐字段以字典/工单为准）

## 三类判据（可组合，全部写入 outliers.csv 的 methods/criterion 列）

1. **物理上下限（bounds）**：字段配置 `qc_min` / `qc_max`。超出即触发；这是硬约束，
   优先于统计判据解释（例如浓度不可能 < 0）。
2. **Tukey IQR（iqr）**：Q1=0.25 分位、Q3=0.75 分位（线性插值），IQR=Q3−Q1；
   围栏 [Q1−k·IQR, Q3+k·IQR]，默认 k=1.5；k 可在 `outliers.iqr_k` 调整。
   仅当 IQR>0 时启用。
3. **MAD 修正 z（mad）**：median=中位数，MAD=median(|x−median|)；
   修正 z = 0.6745·(x−median)/MAD；|z|>3.5 触发（阈值可配 `outliers.mad_threshold`）。
   MAD=0 时不启用该判据（不产生无限 z）。

## 决策（必须写明理由与依据）

| 决策 | 含义 | 授权要求 | 留痕 |
|---|---|---|---|
| `flag`（默认） | 只标记，保留原值不改写 | 无需授权 | `flag_<字段>` 列 + outliers.csv |
| `drop` | 剔除该行 | 必须 `outliers.basis_authorization` 写明工单依据 | dropped.csv reason=outlier:<字段> + change_log(action=outlier_drop) + outliers.csv |
| `winsorize` | 盖帽到触发判据的最紧边界 | 必须 `outliers.basis_authorization` | `<字段>__winsorized` 与 `<字段>__clean` 列 + change_log(action=winsorize) + outliers.csv |

- 未授权却配置了 drop/winsorize：脚本按 `flag` 执行并写入 `uncertainty`
  （issue=outlier_decision_downgraded），不得静默执行删除或改写。
- 统计量默认基于 `__clean`（若发生盖帽）或 `__num`（未盖帽），报告中写明。
- 被剔除的行、被盖帽的原值都保留在 dropped.csv / change_log.csv，不静默消失。

## 禁止

- 禁止仅凭"看起来大"就删值；每个被标记值必须至少命中一条上述判据并写出 criterion。
- 禁止把物理越界值当作缺失（除非字典明确说明它是缺失码）。
- 禁止未经工单授权自动 drop/winsorize。
