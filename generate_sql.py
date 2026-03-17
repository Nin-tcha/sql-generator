#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
generate_sql_v7.py

Génère des INSERT SQL depuis un ou plusieurs CSV.

✅ Supporte --csv, --config, --split (et aussi CSV positionnels).
✅ Permet d'upsert: --conflict-action UPDATE_ALL (ou NOTHING/UPDATE_NAME).
✅ -o accepte un dossier (ex: -o out/) et écrit seed.sql ou 3 fichiers si --split.

Voir -h pour l'aide.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple


REQUIRED_COLUMNS = [
    "id","name","rarity","element","hp","atk","def","vit","pictureUrl",
    "skill1_name","skill1_element","skill1_baseDamage","skill1_scalingStat","skill1_scalingRatio","skill1_cooldown",
    "skill2_name","skill2_element","skill2_baseDamage","skill2_scalingStat","skill2_scalingRatio","skill2_cooldown",
    "skill3_name","skill3_element","skill3_baseDamage","skill3_scalingStat","skill3_scalingRatio","skill3_cooldown",
]


def sql_escape(value: str) -> str:
    return value.replace("'", "''")


def to_int(v: Any) -> int:
    v = "" if v is None else str(v).strip()
    return int(v) if v != "" else 0


def to_float(v: Any) -> float:
    v = "" if v is None else str(v).strip()
    return float(v) if v != "" else 0.0


def read_json_config(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Config JSON must be an object at top-level.")
    return data


def sniff_delimiter(sample: str) -> str | None:
    try:
        sniffer = csv.Sniffer()
        dialect = sniffer.sniff(sample, delimiters=";,	|")
        return dialect.delimiter
    except Exception:
        return None


def read_csv_file(path: Path, delimiter: str = ";") -> Tuple[List[str], List[Dict[str, str]], str]:
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")

    text = path.read_text(encoding="utf-8", errors="replace")
    sample = text[:4096]
    used_delim = delimiter or ";"

    def parse_with(delim: str):
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f, delimiter=delim)
            if reader.fieldnames is None:
                raise ValueError(f"CSV has no header: {path}")
            rows = [row for row in reader if row.get("id") and str(row["id"]).strip()]
            return reader.fieldnames, rows

    fieldnames, rows = parse_with(used_delim)

    # If only 1 header column, delimiter likely wrong -> sniff
    if len(fieldnames) <= 1:
        guessed = sniff_delimiter(sample)
        if guessed and guessed != used_delim:
            fieldnames2, rows2 = parse_with(guessed)
            if len(fieldnames2) > len(fieldnames):
                return fieldnames2, rows2, guessed

    return fieldnames, rows, used_delim


def validate_columns(fieldnames: List[str], used_delimiter: str, path: Path) -> None:
    present = [c for c in fieldnames if c is not None]
    missing = [c for c in REQUIRED_COLUMNS if c not in present]
    if missing:
        present_preview = present[:60]
        hint = ""
        if len(present) <= 1:
            hint = (
                f" Hint: delimiter might be wrong. Currently using '{used_delimiter}'. "
                f"Try --delimiter ',' (or set delimiter in config) if your CSV is comma-separated."
            )
        raise ValueError(
            "\n".join([
                f"CSV missing columns in {path}:",
                f"- Missing ({len(missing)}): {missing}",
                f"- Found   ({len(present)}): {present_preview}{' ...' if len(present) > 60 else ''}",
                f"- Delimiter used: '{used_delimiter}'.{hint}",
            ])
        )


def merge_inputs(paths: List[Path], delimiter: str) -> List[Dict[str, str]]:
    merged_rows: List[Dict[str, str]] = []
    header: List[str] | None = None

    for p in paths:
        fields, rows, used = read_csv_file(p, delimiter=delimiter)
        validate_columns(fields, used, p)

        if header is None:
            header = fields
        else:
            if set(fields) != set(header):
                raise ValueError(f"Incompatible CSV headers between files. {p} differs.")

        merged_rows.extend(rows)

    if header is None:
        raise ValueError("No CSV inputs provided.")
    return merged_rows


def compute_skill_id(monster_id: int, priority: int, skill_index: int, strategy: str) -> int:
    if strategy == "monsterTimes100PlusPriority":
        return monster_id * 100 + priority
    if strategy == "monsterTimes10PlusIndex":
        return monster_id * 10 + skill_index
    raise ValueError(f"Unknown skill id strategy: {strategy}")


def conflict_clause(table: str, mode_or_clause: str) -> str:
    """
    Returns the clause after: ON CONFLICT (id) DO <clause>;
    Accepts:
      - NOTHING
      - UPDATE_NAME
      - UPDATE_ALL
      - raw SQL clause (e.g. "UPDATE SET name=EXCLUDED.name")
    """
    m = (mode_or_clause or "NOTHING").strip()
    up = m.upper()

    if up == "NOTHING":
        return "NOTHING"
    if "UPDATE SET" in up:
        return m
    if up == "UPDATE_NAME":
        return "UPDATE SET name=EXCLUDED.name"

    if up == "UPDATE_ALL":
        if table == "InvocationDefinition":
            return "UPDATE SET name=EXCLUDED.name, dropRate=EXCLUDED.dropRate"
        if table == "MonsterDefinition":
            return (
                "UPDATE SET name=EXCLUDED.name, element=EXCLUDED.element, "
                "baseHp=EXCLUDED.baseHp, baseAtk=EXCLUDED.baseAtk, "
                "baseDef=EXCLUDED.baseDef, baseVit=EXCLUDED.baseVit"
            )
        if table == "SkillDefinition":
            return (
                "UPDATE SET name=EXCLUDED.name, priority=EXCLUDED.priority, cooldown=EXCLUDED.cooldown, "
                "baseAmount=EXCLUDED.baseAmount, levelRatio=EXCLUDED.levelRatio, statMultiplier=EXCLUDED.statMultiplier, "
                "scalingStat=EXCLUDED.scalingStat, monster_definition_id=EXCLUDED.monster_definition_id"
            )
        raise ValueError(f"Unknown table for UPDATE_ALL: {table}")

    raise ValueError(f"Unknown conflictAction: {m}. Use NOTHING / UPDATE_NAME / UPDATE_ALL, or a raw 'UPDATE SET ...' clause.")


def build_invocation_sql(rows: List[Dict[str, str]], conflict_action: str) -> str:
    monster_ids: Set[int] = set()
    clause = conflict_clause("InvocationDefinition", conflict_action)

    parts: List[str] = []
    parts.append("-- InvocationDefinition")
    for r in rows:
        mid = to_int(r["id"])
        if mid in monster_ids:
            raise ValueError(f"Duplicate monster id detected: {mid}")
        monster_ids.add(mid)

        name = sql_escape(r["name"])
        rarity = sql_escape(r["rarity"])
        element = sql_escape(r["element"])

        pictureUrl = sql_escape(r["pictureUrl"])

        hp = to_int(r["hp"])
        atk = to_int(r["atk"])
        deff = to_int(r["def"])
        vit = to_int(r["vit"])

        # basehp, baseatk, basedef, basevit

        parts.append(
            "INSERT INTO InvocationDefinition (id, name, rarity, basehp, baseatk, basedef, basevit, element, pictureUrl)\n"
            f"VALUES ({mid}, '{name}', '{rarity}', '{hp}', '{atk}', '{deff}', '{vit}', '{element}', '{pictureUrl}')\n"
            f"    ON CONFLICT (id) DO {clause};"
        )
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def build_monster_sql(rows: List[Dict[str, str]], conflict_action: str) -> str:
    clause = conflict_clause("MonsterDefinition", conflict_action)

    parts: List[str] = []
    parts.append("-- MonsterDefinition")
    for r in rows:
        mid = to_int(r["id"])
        name = sql_escape(r["name"])
        element = sql_escape(r["element"])
        hp = to_int(r["hp"])
        atk = to_int(r["atk"])
        deff = to_int(r["def"])
        vit = to_int(r["vit"])

        parts.append(
            "INSERT INTO MonsterDefinition (id, name, element, baseHp, baseAtk, baseDef, baseVit)\n"
            f"VALUES ({mid}, '{name}', '{element}', {hp}, {atk}, {deff}, {vit})\n"
            f"    ON CONFLICT (id) DO {clause};"
        )
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def build_skill_sql(
    rows: List[Dict[str, str]],
    conflict_action: str,
    skill_id_strategy: str,
    stat_multiplier_default: float,
) -> str:
    clause = conflict_clause("SkillDefinition", conflict_action)

    skill_ids: Set[int] = set()
    priority_by_skill_index = {1: 3, 2: 2, 3: 1}

    parts: List[str] = []
    parts.append("-- SkillDefinition")
    for r in rows:
        mid = to_int(r["id"])

        for skill_index in (1, 2, 3):
            prio = priority_by_skill_index[skill_index]
            sid = compute_skill_id(mid, prio, skill_index, skill_id_strategy)
            if sid in skill_ids:
                raise ValueError(f"Duplicate skill id detected: {sid} (monster {mid}, skill {skill_index})")
            skill_ids.add(sid)

            sname = sql_escape(r[f"skill{skill_index}_name"])
            selement = sql_escape(r[f"skill{skill_index}_element"])
            cooldown = to_int(r[f"skill{skill_index}_cooldown"])
            base_amount = to_int(r[f"skill{skill_index}_baseDamage"])
            level_ratio = to_float(r[f"skill{skill_index}_scalingRatio"])
            scaling_stat = sql_escape(r[f"skill{skill_index}_scalingStat"])

            parts.append(
                "INSERT INTO SkillDefinition (id, name, element, priority, cooldown, baseAmount, levelRatio, statMultiplier, scalingStat, monster_definition_id)\n"
                f"VALUES ({sid}, '{sname}', '{selement}', {prio}, {cooldown}, {base_amount}, {level_ratio:.3f}, {stat_multiplier_default:.3f}, '{scaling_stat}', {mid})\n"
                f"    ON CONFLICT (id) DO {clause};"
            )
            parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def wrap_transaction(sql: str, enabled: bool) -> str:
    if not enabled:
        return sql
    return "BEGIN;\n\n" + sql.rstrip() + "\n\nCOMMIT;\n"


def resolve_out_target(out_arg: str, cfg_output: str) -> Tuple[str, bool]:
    out = (out_arg or "").strip() or (cfg_output or "").strip() or ""
    if not out:
        return "", False
    p = Path(out)
    is_dir_like = out.endswith("/") or (p.exists() and p.is_dir())
    return out, is_dir_like


def output_paths_for_split(out: str, is_dir_like: bool) -> Tuple[Path, Path, Path]:
    p = Path(out)
    if is_dir_like:
        p.mkdir(parents=True, exist_ok=True)
        return (
            p / "invocation_definitions.sql",
            p / "monster_definitions.sql",
            p / "skill_definitions.sql",
        )
    parent = p.parent
    parent.mkdir(parents=True, exist_ok=True)
    stem = p.stem or "seed"
    return (
        parent / f"{stem}.invocation.sql",
        parent / f"{stem}.monsters.sql",
        parent / f"{stem}.skills.sql",
    )


def output_path_for_single(out: str, is_dir_like: bool, cfg_output: str) -> Path:
    p = Path(out)
    if is_dir_like:
        p.mkdir(parents=True, exist_ok=True)
        fname = Path(cfg_output).name if cfg_output else "seed.sql"
        return p / fname
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate SQL seeds from turtle CSV(s).")

    ap.add_argument("--csv", action="append", default=[], help="CSV path (repeatable).")
    ap.add_argument("--config", default="", help="Path to JSON config file.")
    ap.add_argument("--split", action="store_true", help="Write 3 separate SQL files.")
    ap.add_argument("csv_positional", nargs="*", help="CSV paths (positional, optional).")

    ap.add_argument("-o", "--out", default="", help="Output file path OR directory.")
    ap.add_argument("--delimiter", default="", help="CSV delimiter. If empty, uses config/default.")
    ap.add_argument(
        "--skill-id-strategy",
        default="",
        choices=["", "monsterTimes100PlusPriority", "monsterTimes10PlusIndex"],
        help="Skill id strategy. If empty, uses config/default.",
    )
    ap.add_argument("--stat-multiplier", type=float, default=-1.0, help="Default statMultiplier. If -1, uses config/default.")
    ap.add_argument("--conflict-action", default="", help="NOTHING / UPDATE_NAME / UPDATE_ALL or raw 'UPDATE SET ...'.")
    ap.add_argument("--transaction", action="store_true", help="Wrap output in BEGIN/COMMIT.")

    args = ap.parse_args()

    cfg: Dict[str, Any] = {}
    if args.config:
        cfg = read_json_config(Path(args.config))

    csv_paths: List[str] = []
    csv_paths.extend(args.csv or [])
    csv_paths.extend(args.csv_positional or [])
    if not csv_paths:
        raise SystemExit("ERROR: No CSV provided. Use --csv path/to.csv (repeatable) or positional CSV arguments.")

    delimiter = (args.delimiter or "").strip() or str(cfg.get("delimiter") or ";")
    skill_id_strategy = (args.skill_id_strategy or "").strip() or str(cfg.get("skillIdStrategy") or "monsterTimes100PlusPriority")
    conflict_action = (args.conflict_action or "").strip() or str(cfg.get("conflictAction") or "NOTHING")
    include_tx = bool(args.transaction or cfg.get("transaction") or False)
    split = bool(args.split or cfg.get("split") or False)

    stat_multiplier_default = float(args.stat_multiplier) if args.stat_multiplier >= 0 else float(cfg.get("statMultiplier", 1.0))
    cfg_output = str(cfg.get("output", "seed.sql"))

    out, is_dir_like = resolve_out_target(args.out, cfg_output)

    rows = merge_inputs([Path(p) for p in csv_paths], delimiter=delimiter)

    inv_sql = wrap_transaction(build_invocation_sql(rows, conflict_action), include_tx)
    mon_sql = wrap_transaction(build_monster_sql(rows, conflict_action), include_tx)
    skl_sql = wrap_transaction(build_skill_sql(rows, conflict_action, skill_id_strategy, stat_multiplier_default), include_tx)

    if not out:
        if split:
            print(inv_sql); print(mon_sql); print(skl_sql)
        else:
            print("\n".join([inv_sql.rstrip(), mon_sql.rstrip(), skl_sql.rstrip()]) + "\n")
        return

    if split:
        inv_p, mon_p, skl_p = output_paths_for_split(out, is_dir_like)
        inv_p.write_text(inv_sql, encoding="utf-8")
        mon_p.write_text(mon_sql, encoding="utf-8")
        skl_p.write_text(skl_sql, encoding="utf-8")
        print(f"Wrote split SQL to:\n- {inv_p}\n- {mon_p}\n- {skl_p}")
    else:
        out_p = output_path_for_single(out, is_dir_like, cfg_output)
        out_p.write_text("\n".join([inv_sql.rstrip(), mon_sql.rstrip(), skl_sql.rstrip()]) + "\n", encoding="utf-8")
        print(f"Wrote SQL to {out_p}")


if __name__ == "__main__":
    main()
