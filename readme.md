# 杀戮尖塔 Mod 卡牌导出工具（Java AST + 本地化 JSON → CSV）

基于 Java AST（`javalang`）直接从杀戮尖塔 Mod 源码仓库提取卡牌数值与本地化描述，导出为 UTF-8-SIG 编码的 CSV（Windows Excel 直接双击打开不乱码）。

## 主要特性

- **Java AST 解析**：支持类常量（如 `COST`、`ATTACK_DMG`、`UPGRADE_PLUS_DMG`）、构造函数字段传递（如 `this.misc = 4; this.baseMagicNumber = this.misc;`）以及负费用（`-1` → `X`、`-2` → `无法打出`）。
- **直接指向 Mod 仓库**：自动递归扫描 `main/java/cards/`（或 `src/main/java/cards/`、`data/cards/`）与 `localization/<lang>/*cards*.json`，无需手动复制文件。
- **准确处理占位符与换行**：链式替换 `!D!`、`!B!`、`!M!`，分离基础描述与 `UPGRADE_DESCRIPTION`，默认自动将 `NL` 转为换行符（可加 `--keep-nl` 保留）。
- **零 `pandas` 依赖**：仅需 `javalang`，使用 Python 标准库 `csv` 输出，顺带提取卡牌类型与稀有度。

## 快速开始

```bash
pip install -r requirements.txt

# 直接指向 Mod 仓库根目录（如 ChthollyMod）
python export_cards.py --mod-root /path/to/ChthollyMod --lang zhs --output out/cards_zhs.csv

# 也可以直接指向旧版 study_json/data 目录
python export_cards.py --mod-root study_json/data --output out/output.csv
```

## 常用参数

| 参数 | 说明 | 默认值 |
| --- | --- | --- |
| `--mod-root` | Mod 仓库根目录或包含 `cards/` 与 `*cards*.json` 的目录（必填） | - |
| `--lang` | 语言目录名，如 `zhs` / `zht` / `eng` | `zhs` |
| `--json` | 手动指定卡牌本地化 JSON 路径 | 自动查找 |
| `--output` | 输出 CSV 文件路径 | `out/cards.csv` |
| `--keep-nl` | 保留原始 `NL` 标记，不转为换行符 | 关闭（自动换行） |
