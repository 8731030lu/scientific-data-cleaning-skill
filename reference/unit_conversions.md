# 单位换算速查（v3.2：别名归一 + 量纲内因子；以数据字典/工单为准）

## 单位写法别名（配置与主键比较前自动归一，见 `reference/unit_aliases.csv`）
- 质量/体积：`mg/L` ≡ `mg l-1` ≡ `mg L−1` ≡ `mg·L⁻¹` ≡ `mg*l-1`；
  `μg/mL` ≡ `µg/mL` ≡ `ug/mL` ≡ `ug ml-1`；`ng/mL`、`g/L`、`mg/mL`、`μg/L`、`ng/L` 同理。
- 温度：`°C` ≡ `℃`；摩尔浓度：`μM` ≡ `µM` ≡ `uM`；`mM` 等；注意 `mm`（毫米）与 `mM`（毫摩尔）大小写区分。
- 流速/计数：`mL/min` ≡ `mL min-1`，`L/min`、`μL/min` 同量纲换算；`CFU/mL`↔`CFU/L`、`copies/mL`↔`copies/L`、`IU/mL`↔`IU/L` 各自量纲内换算，不同分析物之间拒绝换算；`s`、`min`、`h` 时间量纲内换算。
- `units.py: canonical_unit()` 实现；主键规范化 flag `"units"` 会把文本中的单位短语统一为规范写法
  （用于"单位写法不一致"的近似重复）；`ug/mL` 等配置单位在运行前自动归一为 `μg/mL`。
- 无法识别的写法不猜：原样保留，换算跳过并标 `unit_uncertain`。

规则：
1. 只执行字典/工单规定的换算；因子写进 rules.csv（逐字段）与 change_log（逐行）。
2. 用 Decimal 计算；输出保留换算后全部有效位；不做无依据的四舍五入。
3. 换算同时保留原值与原单位（源列不动，新增 `<字段>__<目标单位>` 列），保证可逆；
   换算后做反向验证，结果写入 metrics 的 `roundtrip_ok`。
4. 因子不确定（如 ppm 是否按水的密度）时标 `unit_uncertain` 并停止换算，报告说明。
5. 跨表比较前把数值字段统一到 `cross_table.canonical_units`（常用质量浓度倍率见下）。

常用因子（均以字典声明为准；`units.py: unit_conversion_factor()` 支持以下量纲内乘法换算，跨量纲拒绝）：

| 量纲 | 换算 | 因子 |
|---|---|---|
| 质量/体积浓度 | mg/L → μg/mL | 1（1 mg/L = 1 μg/mL） |
| 质量/体积浓度 | g/L → mg/L | 1000 |
| 质量/体积浓度 | mg/L → ng/L | 1e6 |
| 摩尔浓度 | mM → μM | 1e3 |
| 摩尔浓度 | mmol/L → mol/L | 1e-3 |
| 质量 | g → mg | 1e3 |
| 质量 | mg → μg | 1e3 |
| 质量 | μg → ng | 1e3 |
| 长度 | μm → nm | 1e3 |
| 长度 | mm → μm | 1e3 |
| 体积 | L → mL | 1e3 |
| 体积 | mL → μL | 1e3 |
| 质量分数 | % → ppm | 1e4 |
| 质量分数 | ppm → ppb | 1e3 |
| 时间 | h → min | 60 |
| 时间 | min → s | 60 |
| 流速 | L → mL 每分钟（L/min → mL/min） | 1e3 |
| 流速 | mL/min → L/min | 1e-3 |
| 计数浓度 | CFU/mL → CFU/L | 1e3 |
| 计数浓度 | copies/mL → copies/L | 1e3 |
| 计数浓度 | IU/mL → IU/L | 1e3 |
| 温度 | °C → K | +273.15（加法换算，非乘法） |

温度等非乘法换算需显式函数；脚本 config 的 `convert_to.factor` 仅支持乘法换算。
