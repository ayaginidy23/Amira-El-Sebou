"""
profiling.py
Privacy-preserving data profiling.

Scans every used table in the Bronze layer (schema 'public') and
describes each column WITHOUT exposing real values:
  - numbers  -> min, max, negatives, zeros
  - dates    -> date range
  - booleans -> true / false counts
  - json     -> structure only (types and key names)
  - text     -> problem indicators + value "shapes" (for private columns)
                or the actual values (for short code columns like status)

The report is printed and saved to docs/profile_report.txt.
It is used to decide which cleaning rules each table needs.
"""

import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pandas as pd

from db import read_sql
from rules import NULL_TOKENS

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

# Tables that contain data and are used in the project
TABLES = [
    "customers", "customer_addresses", "products", "invoices", "invoice_items",
    "invoice_versions", "payments", "treasury_additions", "partner_transactions",
    "expenses", "manual_product_suggestions", "branches", "sales_people",
    "users", "partners", "supplier_importers", "inventory_locations", "business_rules",
]

# If a column name contains any of these words, it may hold personal or
# free-text data, so we only show the SHAPE of its values, never the values.
PRIVATE_HINTS = (
    "name", "phone", "email", "address", "note", "content", "payload",
    "message", "title", "details", "reason", "description", "path",
    "filename", "url", "label", "snapshot", "value", "key", "password", "token",
)

# Code columns with this many distinct values or fewer show their real values
MAX_VALUES_TO_SHOW = 20

# How many shapes / keys to show
TOP_SHAPES = 6
TOP_KEYS = 10

REPORT_PATH = Path(__file__).resolve().parent.parent / "docs" / "profile_report.txt"


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def shape(value):
    """
    Replace every character with its type so the real value is hidden:
      digit -> 9   English letter -> a   Arabic letter -> ع
    Long runs are compressed:  99999999999 -> 9{11}
      "01012345678"      -> "9{11}"
      "+20 10 1234 5678" -> "+99 99 9{4} 9{4}"
      "محمد احمد"        -> "ع{4} ع{4}"
    """
    s = str(value)
    s = re.sub(r"[0-9٠-٩۰-۹]", "9", s)
    s = re.sub(r"[A-Za-z]", "a", s)
    s = re.sub(r"[\u0600-\u06FF]", "ع", s)
    s = re.sub(
        r"(9+|a+|ع+)",
        lambda m: f"{m.group()[0]}{{{len(m.group())}}}" if len(m.group()) > 2 else m.group(),
        s,
    )
    return s[:40]


def is_private(column_name):
    name = column_name.lower()
    return any(hint in name for hint in PRIVATE_HINTS)


def is_json_column(series):
    """True if the column holds dict/list values (Postgres json/jsonb)."""
    non_null = series.dropna()
    return series.dtype == object and non_null.map(lambda v: isinstance(v, (dict, list))).any()


def to_numeric_if_decimal(series):
    """Postgres 'numeric' columns arrive as Decimal objects; convert them to numbers."""
    non_null = series.dropna()
    if series.dtype == object and len(non_null) and non_null.map(
        lambda v: isinstance(v, (Decimal, int, float)) and not isinstance(v, bool)
    ).all():
        return pd.to_numeric(series, errors="coerce")
    return series


def profile_json(series):
    """Describe a JSON column by its structure only: value types and key names."""
    non_null = series.dropna()
    types = Counter()
    keys = Counter()

    for v in non_null:
        types[type(v).__name__] += 1
        if isinstance(v, dict):
            keys.update(v.keys())
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    keys.update(item.keys())

    # Count distinct values by turning each JSON value into text
    unique = non_null.map(lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False)).nunique()

    line = (f"- {series.name} [json] nulls={series.isna().mean():.0%} unique={unique}"
            f"\n    json types: " + " | ".join(f"{t} ({n})" for t, n in types.items()))
    if keys:
        line += "\n    keys: " + ", ".join(f"{k} ({n})" for k, n in keys.most_common(TOP_KEYS))
    return line


def profile_text(column_name, text_values):
    """Problem indicators + shapes or values for a text column."""
    indicators = {
        "null_like": text_values.str.strip().str.lower().isin(NULL_TOKENS).sum(),
        "arabic_digits": text_values.str.contains(r"[٠-٩۰-۹]").sum(),
        "extra_spaces": ((text_values != text_values.str.strip())
                         | text_values.str.contains(r"\s{2,}")).sum(),
        "mixed_ar_en": (text_values.str.contains(r"[\u0600-\u06FF]")
                        & text_values.str.contains(r"[A-Za-z]")).sum(),
    }
    line = " ".join(f"{k}={v}" for k, v in indicators.items() if v)

    if is_private(column_name):
        top = text_values.map(shape).value_counts().head(TOP_SHAPES)
        line += "\n    shapes: " + " | ".join(f"{p} ({n})" for p, n in top.items())
    elif text_values.nunique() <= MAX_VALUES_TO_SHOW:
        counts = text_values.value_counts()
        line += "\n    values: " + " | ".join(f"{v} ({n})" for v, n in counts.items())

    return line


def profile_column(column_name, series):
    """Build one report line describing a single column."""
    # JSON columns are handled separately (dicts cannot be counted directly)
    if is_json_column(series):
        return profile_json(series.rename(column_name))

    series = to_numeric_if_decimal(series)
    non_null = series.dropna()

    line = (f"- {column_name} [{series.dtype}] "
            f"nulls={series.isna().mean():.0%} unique={non_null.nunique()}")

    if not len(non_null):
        return line + " (empty column)"

    if pd.api.types.is_bool_dtype(series):
        line += f" true={int(non_null.sum())} false={int((~non_null.astype(bool)).sum())}"

    elif pd.api.types.is_numeric_dtype(series):
        line += (f" min={non_null.min()} max={non_null.max()}"
                 f" negatives={(non_null < 0).sum()} zeros={(non_null == 0).sum()}")

    elif pd.api.types.is_datetime64_any_dtype(series):
        line += f" from={non_null.min():%Y-%m-%d} to={non_null.max():%Y-%m-%d}"

    else:
        text_values = non_null[non_null.map(lambda v: isinstance(v, str))]
        if len(text_values):
            line += " " + profile_text(column_name, text_values)
        else:
            line += " (other type)"

    return line


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    lines = []

    def out(text=""):
        print(text)
        lines.append(text)

    for table in TABLES:
        df = read_sql(f'SELECT * FROM public."{table}"')
        out("")
        out("=" * 70)
        out(f"TABLE: {table}  |  {len(df)} rows x {df.shape[1]} columns")
        out("=" * 70)
        for column in df.columns:
            out(profile_column(column, df[column]))

    REPORT_PATH.parent.mkdir(exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nReport saved to: {REPORT_PATH}")


if __name__ == "__main__":
    main()