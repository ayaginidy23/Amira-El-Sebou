"""
rule_cleaning.py
Bronze (schema 'public') -> Silver (schema 'silver'): rule-based cleaning.

Rules were decided from docs/profile_report.txt.
Bronze is never modified. Every table is read from Bronze, cleaned,
and written to Silver with the same name.

Rows with a problem are never deleted. Instead, a 'dq_flags' column
records what was found (e.g. "sale_price_negative;cost_price_zero").

A table-level summary is saved to silver.dq_cleaning_report.
"""

from decimal import Decimal

import pandas as pd

from db import read_sql, run_sql, write_table
from rules import clean_text, clean_phone, clean_email

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

# Prices at or above this value are placeholders, not real prices
SENTINEL_PRICE = 999_999

# Per-table rules. Keys:
#   drop          columns to remove (empty, constant, or sensitive)
#   phone         columns cleaned with clean_phone
#   email         columns cleaned with clean_email
#   codes         short code columns -> lowercase (NEW -> new)
#   price         negative or sentinel -> NULL + flag; zero -> flag only
#   zero_to_null  zero means "unknown" -> NULL + flag
#   flag_amount   negative / zero / very large -> flag only (value kept)
#   int           float id columns with NULLs -> nullable integer
CONFIG = {
    "customers": {
        "phone": ["phone"],
        "email": ["email"],
    },
    "customer_addresses": {},
    "products": {
        "drop": ["category_id", "image_url", "low_stock_threshold", "favorite",
                 "inventory_managed", "needs_setup", "inventory_origin"],
        "price": ["sale_price", "cost_price"],
        "zero_to_null": ["cost_price"],
    },
    "invoices": {
        "drop": ["supplier_id", "party_type", "is_supplier_importer", "is_draft",
                 "discount_type", "shipping_required", "shipping_price",
                 "shipping_address", "shipping_receiver_name",
                 "shipping_receiver_phone", "shipping_notes", "shipping_status",
                 "due_date", "payment_notes"],
        "codes": ["status", "payment_status"],
        "int": ["cancelled_by_id"],
    },
    "invoice_items": {
        "drop": ["inventory_location_id"],
        "codes": ["price_review_status", "price_review_action"],
        "zero_to_null": ["unit_cost_price"],
        "int": ["product_id", "price_reviewed_by_id"],
    },
    "invoice_versions": {},
    "payments": {
        "codes": ["method"],
    },
    "treasury_additions": {
        "drop": ["branch_id"],
        "codes": ["method"],
        "flag_amount": ["amount"],
    },
    "partner_transactions": {
        "drop": ["branch_id"],
        "codes": ["transaction_type", "method"],
    },
    "expenses": {
        "codes": ["method"],
        "flag_amount": ["amount"],
    },
    "manual_product_suggestions": {
        "codes": ["status"],
        "int": ["invoice_item_id", "product_id", "reviewed_by_id"],
    },
    "branches": {
        "phone": ["phone"],
    },
    "sales_people": {},
    "users": {
        "drop": ["password_hash", "token_version", "age", "avatar_url",
                 "last_login_at", "gmail", "phone", "address"],
        "codes": ["role"],
        "int": ["branch_id"],
    },
    "partners": {},
    "supplier_importers": {
        "drop": ["customer_id"],
        "phone": ["phone"],
        "codes": ["party_type"],
    },
    "inventory_locations": {
        "codes": ["location_type"],
        "int": ["branch_id"],
    },
    "business_rules": {
        "drop": ["updated_by_id"],
    },
}

# Columns never auto-dropped even if they end up empty
KEEP_ALWAYS = {"id"}


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def decimals_to_numbers(df):
    """Postgres 'numeric' columns arrive as Decimal objects; convert to float."""
    for col in df.columns:
        non_null = df[col].dropna()
        if df[col].dtype == object and len(non_null) and non_null.map(
            lambda v: isinstance(v, Decimal)
        ).all():
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


class FlagCollector:
    """Collects data-quality flags per row, e.g. 'sale_price_negative;cost_price_zero'."""

    def __init__(self, index):
        self.flags = pd.Series("", index=index, dtype="object")
        self.counts = {}

    def add(self, mask, label):
        mask = mask.fillna(False)
        n = int(mask.sum())
        if n:
            self.flags[mask] = self.flags[mask] + label + ";"
            self.counts[label] = self.counts.get(label, 0) + n

    def as_column(self):
        cleaned = self.flags.str.rstrip(";")
        return cleaned.where(cleaned != "", None)


def count_changed(before, after):
    """Number of text cells whose value changed (ignoring cells null in both)."""
    both_null = before.isna() & after.isna()
    return int(((before != after) & ~both_null).sum())


# ---------------------------------------------------------------------
# Cleaning one table
# ---------------------------------------------------------------------

def clean_table(table, rules):
    df = read_sql(f'SELECT * FROM public."{table}"')
    cols_bronze = df.shape[1]
    flags = FlagCollector(df.index)
    stats = {"invalid_phones": 0, "invalid_emails": 0, "cells_changed": 0}

    # 1) Drop columns decided from the profile
    to_drop = [c for c in rules.get("drop", []) if c in df.columns]
    df = df.drop(columns=to_drop)

    # 2) Decimal -> number
    df = decimals_to_numbers(df)

    # 3) Generic text cleaning on every text column
    text_cols = df.select_dtypes("object").columns
    before_text = df[text_cols].copy()
    df[text_cols] = df[text_cols].map(clean_text)

    # 4) Phones
    for col in rules.get("phone", []):
        if col in df.columns:
            cleaned = df[col].map(clean_phone)
            stats["invalid_phones"] += int((df[col].notna() & cleaned.isna()).sum())
            flags.add(df[col].notna() & cleaned.isna(), f"{col}_invalid")
            df[col] = cleaned

    # 5) Emails
    for col in rules.get("email", []):
        if col in df.columns:
            cleaned = df[col].map(clean_email)
            stats["invalid_emails"] += int((df[col].notna() & cleaned.isna()).sum())
            flags.add(df[col].notna() & cleaned.isna(), f"{col}_invalid")
            df[col] = cleaned

    # 6) Code columns -> lowercase
    for col in rules.get("codes", []):
        if col in df.columns:
            df[col] = df[col].map(lambda v: v.lower() if isinstance(v, str) else v)

    # 7) Prices: negative / sentinel -> NULL + flag, zero -> flag only
    for col in rules.get("price", []):
        if col in df.columns:
            negative = df[col] < 0
            sentinel = df[col] >= SENTINEL_PRICE
            flags.add(negative, f"{col}_negative")
            flags.add(sentinel, f"{col}_sentinel")
            flags.add(df[col] == 0, f"{col}_zero")
            df.loc[negative | sentinel, col] = None

    # 8) Zero means unknown -> NULL + flag
    for col in rules.get("zero_to_null", []):
        if col in df.columns:
            zero = df[col] == 0
            flags.add(zero, f"{col}_unknown")
            df.loc[zero, col] = None

    # 9) Suspicious amounts -> flag only (value kept for App 4 to investigate)
    for col in rules.get("flag_amount", []):
        if col in df.columns:
            flags.add(df[col] < 0, f"{col}_negative")
            flags.add(df[col] == 0, f"{col}_zero")
            flags.add(df[col] >= SENTINEL_PRICE, f"{col}_very_large")

    # 10) Float id columns -> nullable integers (3.0 -> 3)
    for col in rules.get("int", []):
        if col in df.columns:
            df[col] = df[col].round().astype("Int64")

    # 11) Date logic: updated before created
    if {"created_at", "updated_at"} <= set(df.columns):
        flags.add(df["updated_at"] < df["created_at"], "updated_before_created")

    # 12) Count changed text cells (JSON columns excluded)
    for col in text_cols:
        if col in df.columns and before_text[col].map(lambda v: isinstance(v, str)).any():
            stats["cells_changed"] += count_changed(before_text[col], df[col])

    # 13) Auto-drop columns that are completely empty after cleaning
    empty_cols = [c for c in df.columns if df[c].isna().all() and c not in KEEP_ALWAYS]
    df = df.drop(columns=empty_cols)

    # 14) Attach flags and write to Silver
    df["dq_flags"] = flags.as_column()
    write_table(df, table, schema="silver")

    return {
        "table": table,
        "rows": len(df),
        "cols_bronze": cols_bronze,
        "cols_silver": df.shape[1],
        "dropped_by_rule": ", ".join(to_drop),
        "dropped_empty": ", ".join(empty_cols),
        "cells_changed": stats["cells_changed"],
        "invalid_phones": stats["invalid_phones"],
        "invalid_emails": stats["invalid_emails"],
        "flagged_rows": int(df["dq_flags"].notna().sum()),
        "flags": ", ".join(f"{k}={v}" for k, v in flags.counts.items()),
    }


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    run_sql("CREATE SCHEMA IF NOT EXISTS silver")

    report = []
    for table, rules in CONFIG.items():
        summary = clean_table(table, rules)
        report.append(summary)
        print(f"OK  {table:28} rows={summary['rows']:<5} "
              f"cols {summary['cols_bronze']}->{summary['cols_silver']:<3} "
              f"changed={summary['cells_changed']:<5} flagged={summary['flagged_rows']}")

    report_df = pd.DataFrame(report)
    write_table(report_df, "dq_cleaning_report", schema="silver")

    print("\nFlags per table:")
    for row in report:
        if row["flags"]:
            print(f"  {row['table']:28} {row['flags']}")

    print("\nAuto-dropped empty columns:")
    for row in report:
        if row["dropped_empty"]:
            print(f"  {row['table']:28} {row['dropped_empty']}")

    print("\nDone. Full summary saved to silver.dq_cleaning_report")


if __name__ == "__main__":
    main()