# Gacha CSV -> SQL Seed Generator

This project converts a monster catalog (in CSV) into seed script for:

- `InvocationDefinition`
- `MonsterDefinition`
- `SkillDefinition`


## Output

By default it generates 4 files:

- `out/invocation_definition.sql`
- `out/monster_definition.sql`
- `out/skill_definition.sql`
- `out/all.sql` (combined)

For Postgres, inserts use: `ON CONFLICT (id) DO NOTHING`.

## Requirements

- Python 3.10+
- No dependencies (stdlib only)

## Quick start

```bash
python3 scripts/generate_sql.py --csv data/turtles.csv
```


## Adding new SQL columns (imageUrl, description, ...)

Instead of modifying Python, you modify a **JSON config**.

Example: map CSV fields to extra SQL columns:

```bash
python3 scripts/generate_sql.py \
  --csv data/turtles_gacha.csv \
  --config config/config.example.json
```

Open `config/config.example.json` to see the structure:

- You map **SQL column name** -> **CSV column name**
- The generator automatically adds them to the `INSERT` statements

### Recommended mappings for your CSV

- `imageUrl` -> `pictureUrl`
- `description` -> `punExplanation` (or `pictureAlt`)

## Skill IDs and priorities

The generator computes `SkillDefinition.id` deterministically (configurable):

- `monsterTimes100PlusPriority` (default): `id = monsterId * 100 + priority`
- `monsterTimes10PlusIndex`: `id = monsterId * 10 + skillIndex`

Priorities are also configurable:

```json
"skills": {
  "priorities": { "skill1": 3, "skill2": 2, "skill3": 1 }
}
```

If you want `skill1=1`, `skill2=2`, `skill3=3`, just edit the config.

## Notes

- The CSV may include `sourcePostUrl` / `pictureUrl`. They are only used if you map them via config.
- If you enable `validateDropRateSum`, the tool prints a warning if sum != 100.000.

## Typical workflow

1. Put your CSV into `data/`
2. Create a config in `config/`
3. Run the generator
4. Run generated SQL in your DB

## License

Do whatever you want with it.
