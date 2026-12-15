# 编码判定与乱码修复规程

## 判定顺序（写进 run_log 的证据）
按 `utf-8-sig → utf-8 → gb18030 → big5 → cp1252 → latin-1 → utf-16` 逐个尝试：
- 选第一个"整文件解码无错误且无替换符"的编码；
- 全部失败时选替换符最少者，并记录：字节数、错误字节位置（前 3 处）、替换符数量。
- BOM（`FF FE`/`FE FF`）直接判 utf-16。

配套脚本 `scripts/run_cleaning.py` 的 `detect_encoding()` 已实现上述逻辑。

## 常见故障形态与修复条件（必须字节级证据充分才修）
| 形态 | 成因 | 修复 |
|---|---|---|
| UTF-8 中文被 latin-1/cp1252 解码成 `ä¸­æ–‡` 类 | UTF-8 字节按 latin-1 读入 | 用原字节重新按 UTF-8 解码（encode('latin-1').decode('utf-8')），逐单元格验证后记 change_log |
| GBK 字节按 UTF-8 读入出现 `�` 替换符 | 编码声明错误 | 用原字节按 gb18030 解码；替换符位置必须与非法 UTF-8 字节位置吻合才修 |
| 全角/半角混杂、零宽字符 | 存储层混入 | NFKC 规范化仅用于主键；正文数值用全角数字映射，不乱动其他字符 |

## 修复纪律
1. 修复前备份：原始文件在 `/app/work/raw_snapshot/` 中不动。
2. 每个修复单元格写 change_log（原值→新值、动作=encoding_repair、依据=字节证据描述）。
3. 修复后抽查 ≥5 个单元格与字典词表对照；抽查结果写 run_log。
4. 证据不足时不修：保持原样，标 `encoding_uncertain`，写入 uncertainty 列表与质量报告。
5. 交付文件统一 UTF-8；CSV 不强制 BOM，run_log 注明。
