"""Export Slay the Spire mod card data directly from a Java mod repo to CSV.

Uses Java AST parsing (`javalang`) instead of brittle regex so class constants
(e.g. `COST`, `ATTACK_DMG`, `UPGRADE_PLUS_DMG`), constructor field references
(e.g. `this.misc = 4; this.baseMagicNumber = this.misc;`), negative costs
(`-1`, `-2`), nested card directories, and multi-placeholder descriptions are
handled cleanly.

Usage:
    pip install -r requirements.txt
    python export_cards.py --mod-root /path/to/ChthollyMod --lang zhs --output out/cards_zhs.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import javalang
from javalang import tree as jt

TYPE_LABELS = {
    "ATTACK": "攻击",
    "SKILL": "技能",
    "POWER": "能力",
    "STATUS": "状态",
    "CURSE": "诅咒",
}

RARITY_LABELS = {
    "BASIC": "基础",
    "COMMON": "普通",
    "UNCOMMON": "罕见",
    "RARE": "稀有",
    "SPECIAL": "特殊",
    "CURSE": "诅咒",
}


@dataclass
class CardStats:
    card_id: str
    cost: int | None = None
    upgrade_cost: int | None = None
    damage: int | None = None
    upgrade_damage: int = 0
    block: int | None = None
    upgrade_block: int = 0
    magic: int | None = None
    upgrade_magic: int = 0
    card_type: str = ""
    rarity: str = ""
    source_file: str = ""


def extract_assigned_field(lhs: Any) -> str | None:
    """Return the field name for either `this.baseDamage` or `baseDamage`."""
    if isinstance(lhs, jt.MemberReference):
        return lhs.member
    if isinstance(lhs, jt.This) and lhs.selectors:
        first = lhs.selectors[0]
        if isinstance(first, jt.MemberReference):
            return first.member
    return None


def eval_int_node(expr: Any, constants: dict[str, int]) -> int | None:
    """Resolve an int literal, unary minus, constant/this.field reference, or +/-/* expr."""
    if expr is None:
        return None
    prefix_ops = getattr(expr, "prefix_operators", None) or []
    if isinstance(expr, jt.Literal):
        raw = str(expr.value).rstrip("lLfFdD")
        try:
            val = int(raw, 0)
        except ValueError:
            return None
    elif isinstance(expr, jt.MemberReference):
        val = constants.get(expr.member)
        if val is None:
            return None
    elif isinstance(expr, jt.This):
        member = extract_assigned_field(expr)
        val = constants.get(member) if member else None
        if val is None:
            return None
    elif isinstance(expr, jt.BinaryOperation):
        left = eval_int_node(expr.operandl, constants)
        right = eval_int_node(expr.operandr, constants)
        if left is None or right is None:
            return None
        if expr.operator == "+":
            val = left + right
        elif expr.operator == "-":
            val = left - right
        elif expr.operator == "*":
            val = left * right
        else:
            return None
    else:
        return None

    for op in reversed(prefix_ops):
        if op == "-":
            val = -val
    return val


def eval_string_literal(expr: Any) -> str | None:
    if isinstance(expr, jt.Literal) and isinstance(expr.value, str):
        if len(expr.value) >= 2 and expr.value[0] == '"' and expr.value[-1] == '"':
            return expr.value[1:-1]
    return None


def extract_enum_member(expr: Any) -> str:
    if isinstance(expr, jt.MemberReference):
        return expr.member
    return ""


def parse_card_java(java_path: Path) -> CardStats | None:
    """Parse a single Slay the Spire card `.java` file via Java AST."""
    source = java_path.read_text(encoding="utf-8")
    try:
        cu = javalang.parse.parse(source)
    except javalang.parser.JavaSyntaxError as exc:
        print(f"[WARN] Failed to parse {java_path}: {exc}")
        return None

    target_cls: jt.ClassDeclaration | None = None
    for type_decl in cu.types:
        if isinstance(type_decl, jt.ClassDeclaration) and "abstract" not in type_decl.modifiers:
            target_cls = type_decl
            break
    if target_cls is None:
        return None

    # 1. Collect class-level constants (int fields and card ID string)
    int_env: dict[str, int] = {}
    card_id = target_cls.name
    for field in target_cls.fields:
        for decl in field.declarators:
            if decl.name == "ID":
                lit = eval_string_literal(decl.initializer)
                if lit:
                    card_id = lit
            val = eval_int_node(decl.initializer, int_env)
            if val is not None:
                int_env[decl.name] = val

    stats = CardStats(card_id=card_id, source_file=str(java_path))

    # 2. Parse constructor: super(...) + field assignments (including `this.misc = 4`)
    for ctor in target_cls.constructors:
        for _, node in ctor.filter(jt.SuperConstructorInvocation):
            args = node.arguments or []
            # CustomCard super(id, name, img, cost, rawDescription, type, color, rarity, target)
            if len(args) >= 9:
                stats.cost = eval_int_node(args[3], int_env)
                stats.card_type = extract_enum_member(args[5])
                stats.rarity = extract_enum_member(args[7])

        for _, assign in ctor.filter(jt.Assignment):
            field_name = extract_assigned_field(assign.expressionl)
            if not field_name:
                continue
            val = eval_int_node(assign.value, int_env)
            if val is None:
                continue
            int_env[field_name] = val
            if field_name == "baseDamage":
                stats.damage = val
            elif field_name == "baseBlock":
                stats.block = val
            elif field_name == "baseMagicNumber":
                stats.magic = val

    # 3. Parse upgrade() method
    for method in target_cls.methods:
        if method.name != "upgrade":
            continue
        for _, call in method.filter(jt.MethodInvocation):
            if not call.arguments:
                continue
            arg_val = eval_int_node(call.arguments[0], int_env)
            if arg_val is None:
                continue
            if call.member == "upgradeDamage":
                stats.upgrade_damage = arg_val
            elif call.member == "upgradeBlock":
                stats.upgrade_block = arg_val
            elif call.member == "upgradeMagicNumber":
                stats.upgrade_magic = arg_val
            elif call.member == "upgradeBaseCost":
                stats.upgrade_cost = arg_val

    return stats


def format_cost(cost: int | None, upgrade_cost: int | None) -> str:
    def render(c: int | None) -> str:
        if c is None:
            return "?"
        if c == -1:
            return "X"
        if c == -2:
            return "无法打出"
        return str(c)

    base = render(cost)
    if upgrade_cost is not None and upgrade_cost != cost:
        return f"{base}->{render(upgrade_cost)}"
    return base


def replace_placeholder(text: str, token: str, value: int | None) -> str:
    """Replace STS placeholders (!D!, !B!, !M!) while preserving `NL ` separation."""
    if value is None:
        return text
    pattern = re.compile(rf"(NL)?[ \t]*{re.escape(token)}[ \t]*")
    return pattern.sub(lambda m: f"NL {value}" if m.group(1) else str(value), text)


def format_description(
    template: str | None,
    damage: int | None,
    block: int | None,
    magic: int | None,
    keep_nl: bool = False,
) -> str:
    if not template:
        return ""
    result = template
    result = replace_placeholder(result, "!D!", damage)
    result = replace_placeholder(result, "!B!", block)
    result = replace_placeholder(result, "!M!", magic)
    if not keep_nl:
        lines = [line.strip() for line in re.split(r"[ \t]*NL[ \t]*", result)]
        result = "\n".join(lines).strip()
    return result


def find_localization_json(mod_root: Path, lang: str) -> Path:
    search_dirs = [
        mod_root / "main" / "resources" / "localization" / lang,
        mod_root / "src" / "main" / "resources" / "localization" / lang,
        mod_root,
    ]
    for loc_dir in search_dirs:
        if loc_dir.exists():
            candidates = sorted(loc_dir.glob("*cards*.json"))
            if candidates:
                return candidates[0]
    raise FileNotFoundError(
        f"No *cards*.json found under {mod_root} (lang={lang})"
    )


def find_java_root(mod_root: Path) -> Path:
    for rel in (
        "main/java/cards",
        "src/main/java/cards",
        "cards",
        "main/java",
        "src/main/java",
    ):
        p = mod_root / rel
        if p.exists():
            return p
    return mod_root


def export_mod_cards(
    mod_root: Path,
    lang: str,
    output_csv: Path,
    json_override: Path | None = None,
    keep_nl: bool = False,
) -> tuple[int, list[str]]:
    json_path = json_override or find_localization_json(mod_root, lang)
    java_root = find_java_root(mod_root)

    all_cards_data: dict[str, dict[str, Any]] = json.loads(
        json_path.read_text(encoding="utf-8")
    )

    parsed_by_id: dict[str, CardStats] = {}
    parsed_by_stem: dict[str, CardStats] = {}
    for java_file in sorted(java_root.rglob("*.java")):
        stats = parse_card_java(java_file)
        if stats is not None:
            parsed_by_id[stats.card_id] = stats
            parsed_by_stem[java_file.stem] = stats

    rows: list[dict[str, str]] = []
    warnings: list[str] = []

    for card_key, card_data in all_cards_data.items():
        stats = parsed_by_id.get(card_key) or parsed_by_stem.get(card_key)
        if stats is None:
            warnings.append(f"未找到对应 Java 文件: {card_key}")
            stats = CardStats(card_id=card_key)

        base_tpl = card_data.get("DESCRIPTION") or ""
        upg_tpl = card_data.get("UPGRADE_DESCRIPTION") or base_tpl

        base_desc = format_description(
            base_tpl, stats.damage, stats.block, stats.magic, keep_nl=keep_nl
        )
        upg_desc = format_description(
            upg_tpl,
            stats.damage + stats.upgrade_damage if stats.damage is not None else None,
            stats.block + stats.upgrade_block if stats.block is not None else None,
            stats.magic + stats.upgrade_magic if stats.magic is not None else None,
            keep_nl=keep_nl,
        )

        rows.append(
            {
                "ID": card_key,
                "名称": str(card_data.get("NAME") or ""),
                "类型": TYPE_LABELS.get(stats.card_type, stats.card_type),
                "稀有度": RARITY_LABELS.get(stats.rarity, stats.rarity),
                "费用": format_cost(stats.cost, stats.upgrade_cost),
                "描述": base_desc,
                "升级描述": upg_desc,
            }
        )

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["ID", "名称", "类型", "稀有度", "费用", "描述", "升级描述"]
    with output_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return len(rows), warnings


def main() -> None:
    parser = argparse.ArgumentParser(
        description="从杀戮尖塔 Mod 的 Java 源码与本地化 JSON 导出卡牌 CSV"
    )
    parser.add_argument("--mod-root", type=Path, required=True, help="Mod 仓库根目录（如 ChthollyMod）或 data 目录")
    parser.add_argument("--lang", default="zhs", help="语言目录名，如 zhs / zht / eng（默认 zhs）")
    parser.add_argument("--json", type=Path, default=None, help="可选：手动指定 cards JSON 路径")
    parser.add_argument("--output", type=Path, default=Path("out/cards.csv"), help="输出 CSV 路径")
    parser.add_argument("--keep-nl", action="store_true", help="保留原始 NL 标记（默认自动转为换行符）")
    args = parser.parse_args()

    count, warnings = export_mod_cards(
        mod_root=args.mod_root,
        lang=args.lang,
        output_csv=args.output,
        json_override=args.json,
        keep_nl=args.keep_nl,
    )
    print(f"成功导出 {count} 张卡牌 -> {args.output}")
    for w in warnings:
        print(f"[WARN] {w}")


if __name__ == "__main__":
    main()
