# 编码判定与乱码修复规程（v3）

## 第一层：文件级编码判定（写进 run_log 的证据）
按 `utf-8-sig → utf-8 → gb18030 → big5 → cp1252 → latin-1 → utf-16` 逐个尝试：
- 选第一个"整文件解码无错误且无替换符"的编码；
- 全部失败时选替换符最少者，并记录：字节数、错误字节位置（前 3 处）、替换符数量。
- BOM（`FF FE`/`FE FF`）直接判 utf-16。

配套脚本 `scripts/run_cleaning.py` 的 `detect_encoding()` 已实现上述逻辑。

## 第二层：单元格级乱码修复（v3 已实现：`repair_mojibake` / `sanitize_text`）
按候选链逐格尝试，**只在证据充分时修**：
| 形态 | 示例 | 成因 | 修复链 |
|---|---|---|---|
| UTF-8 被 cp1252/latin-1 解码 | `Î¼g/mL`→`μg/mL`、`ä¸­æ–‡`→`中文`、`10Â°C`→`10°C`、`â€“`→`–` | UTF-8 字节按西文编码读入 | `cp1252/latin-1 → utf-8` |
| GBK/GB18030 字节被 latin-1 解码 | `ÖÐÎÄ`→`中文` | GBK 字节按西文编码读入 | `latin-1 → gb18030`（要求候选 CJK≥2 且 ASCII 字母不多于 CJK） |
| 双重编码 | `ÃƒÂ©`→`é` | UTF-8→latin-1 重复两次 | 最多迭代 2 轮；优先 UTF-8 方向 |
| 零宽/NBSP/全角空格/首尾空白 | `S-01\u200b`、`a\u00a0b` | 存储层混入 | 删除 `U+200B/200C/200D/FEFF/2060`，NBSP/全角空格→空格，strip |

硬规则：
1. 候选必须解码成功、无 `\ufffd`、无控制字符、长度不增；UTF-8 方向优先，只有 UTF-8 方向无可行候选才走 GB18030。
2. 合法拉丁文本（`Müller`、`café`）与纯 ASCII 不得误修（候选无收益即拒绝）。
3. 有改动就：原值存 `<字段>__raw`，标记 `<字段>__repair_flag`（`encoding_repair:<chain>` / `whitespace_normalize`），
   逐条写 change_log（action=`encoding_repair` / `whitespace_normalize`，basis 记录 mojibake 指标变化与 chain）。
4. 出现 `�` 或无法判定的编码：保持原样，标 `encoding_uncertain`，写入 uncertainty 与质量报告，不猜。
5. 修复发生在缺失分型与数值解析之前；修复后的文本再做缺失码/number/date 解析。
6. 正文全角/半角与零宽只在上述字符集内清理；不随意 NFKC 整段文本（主键规范化才用 NFKC）。

## 修复纪律
1. 修复前备份：原始文件在 `/app/work/raw_snapshot/` 中不动。
2. 每个修复单元格写 change_log（原值→新值、动作、规则、依据）。原值列可逆。
3. 修复后抽查 ≥5 个单元格与字典词表对照；抽查结果写 run_log。
4. 证据不足时不修：保持原样并标 uncertainty。
5. 交付文件统一 UTF-8；CSV 不强制 BOM，run_log 注明。
