"""
Removes employee names from AI-written and alert texts, replacing them with IDs.

The executive brief (written by the local LLM) and some alert titles can mention a
salesperson by name. Dashboards should show "Salesperson #12" instead.

How: reads the salespeople (gold.dim_sales_people) and replaces, as whole words, every full name with the person's ID, and every
first name too (with the ID if only one person has it, else "a salesperson"), in:
  - gold.executive_brief : headline / summary / actions (Arabic + English) and facts_json
  - gold.alerts          : title, title_ar
Deterministic (no LLM). Prints only counts, never names.

Run after executive.py and before brief_english.py (run_all.py does this):
    cd D:\\project4\\analytics
    python anonymize_texts.py
"""
import re
import pandas as pd

from common import read_sql, write_gold

TABLES = {
    "executive_brief": ["headline_ar", "summary_ar", "actions_ar", "facts_json",
                        "headline_en", "summary_en", "actions_en"],
    "alerts": ["title", "title_ar"],
}
PREFIX = r"((?:[وبلف]{1,2})?)"  # Arabic glues و / ب / ل / ف to a name; kept in the output


SOURCES = ["gold.dim_sales_people", "silver.sales_people"]


def _is_text(series: pd.Series) -> bool:
    # pandas 3 stores text as the new "str" dtype, older pandas as object
    return pd.api.types.is_string_dtype(series) or series.dtype == object


def load_people() -> list[tuple[str, str]]:
    """[(name, id)] from the salespeople table; finds the id and name columns itself."""
    for source in SOURCES:
        try:
            df = read_sql(f"select * from {source}")
        except Exception:
            continue
        id_col = next((c for c in df.columns if c in ("sales_person_id", "salesperson_id", "id")), df.columns[0])
        name_cols = [c for c in df.columns
                     if c != id_col and _is_text(df[c]) and any(k in c.lower() for k in ("name", "person", "employee"))]
        print(f"{source}: id column '{id_col}', name columns {name_cols} (column names only)")
        people = []
        for _, row in df.iterrows():
            for col in name_cols:
                value = str(row[col]).strip() if pd.notna(row[col]) else ""
                if len(value) >= 3 and not value.replace(".", "").isdigit():
                    people.append((value, str(row[id_col]).split(".")[0]))
        if people:
            return people
    return []


def build_patterns(people):
    """
    Full names first (longest first) -> the person's ID.
    Then first names: unique to one person -> that ID; shared by several -> a generic label (pid None).
    """
    patterns = []
    for name, pid in sorted(people, key=lambda p: -len(p[0])):
        patterns.append((re.compile(rf"(?<!\w){PREFIX}{re.escape(name)}(?!\w)"), pid))
    owners = {}
    for name, pid in people:
        parts = name.split()
        if len(parts) > 1 and len(parts[0]) >= 3:
            owners.setdefault(parts[0], set()).add(pid)
    for first, pids in owners.items():
        pid = next(iter(pids)) if len(pids) == 1 else None
        patterns.append((re.compile(rf"(?<!\w){PREFIX}{re.escape(first)}(?!\w)"), pid))
    return patterns


def replace(text, patterns, arabic: bool):
    if not isinstance(text, str) or not text:
        return text, 0
    count = 0
    for pattern, pid in patterns:
        if pid is None:
            label = "أحد المندوبين" if arabic else "a salesperson"
        else:
            label = f"المندوب رقم {pid}" if arabic else f"Salesperson #{pid}"
        text, n = pattern.subn(lambda m, lb=label: m.group(1) + lb, text)
        count += n
    return text, count


def main():
    people = load_people()
    if not people:
        print("No salespeople names found - nothing to do.")
        return
    patterns = build_patterns(people)
    print(f"{len(people)} names loaded, {len(patterns)} patterns")

    for table, columns in TABLES.items():
        try:
            df = read_sql(f"select * from gold.{table}")
        except Exception as exc:
            print(f"- {table}: skipped ({exc.__class__.__name__})")
            continue
        total = 0
        for col in [c for c in columns if c in df.columns]:
            arabic = col.endswith("_ar") or col == "facts_json"
            results = [replace(v, patterns, arabic) for v in df[col]]
            df[col] = [r[0] for r in results]
            total += sum(r[1] for r in results)
        if total:
            write_gold(df, table)
        print(f"- {table}: {total} name mentions replaced with IDs")


if __name__ == "__main__":
    main()