"""
data_quality_checks.py
Financial consistency checks on the Silver layer (no AI, runs in seconds).

Verifies that the numbers inside the data agree with each other:
  - invoice math   (total, items, balance)
  - payments       (recorded payments vs paid_amount)
  - statuses       (payment_status vs amounts)
  - cancellations  (cancelled invoices that still hold money -> refund due)
  - orphans        (rows pointing to invoices that do not exist)

Checks only REPORT problems. They never change the data.

Input : silver.invoices, silver.invoice_items, silver.payments, silver.business_rules
Output: silver.dq_check_failures  (one row per failed check per record)
        silver.dq_check_summary   (one row per check: failed / checked / pass rate)
        silver.derived_refunds    (money to return on cancelled invoices)
"""

import json

import pandas as pd

from db import read_sql, write_table

# Differences smaller than this are rounding, not errors
TOLERANCE = 0.01


# ---------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------

def load_data():
    invoices = read_sql("""
        SELECT id, status, subtotal, discount_value, discount_amount, total,
               paid_amount, remaining_amount, payment_status, cancelled_at
        FROM silver.invoices
    """)
    items = read_sql("""
        SELECT id, invoice_id, quantity, unit_sale_price, line_total
        FROM silver.invoice_items
    """)
    payments = read_sql("""
        SELECT id, invoice_id, amount, paid_at
        FROM silver.payments
    """)
    return invoices, items, payments


def load_refund_limit():
    """Read max_refund_without_approval from the business rules (None if missing)."""
    rules = read_sql("SELECT key, value FROM silver.business_rules")
    row = rules[rules["key"] == "max_refund_without_approval"]
    if row.empty:
        return None
    value = row["value"].iloc[0]
    value = json.loads(value) if isinstance(value, str) else value
    return value.get("amount")


# ---------------------------------------------------------------------
# Check collector
# ---------------------------------------------------------------------

class CheckCollector:
    """Stores every failed record and a summary line for every check."""

    def __init__(self):
        self.failures = []
        self.summary = []

    def add(self, check, description, entity, df, failed_mask, expected=None, actual=None):
        failed_mask = failed_mask.fillna(False)
        failed = df[failed_mask]

        self.summary.append({
            "check": check,
            "description": description,
            "entity": entity,
            "checked": len(df),
            "failed": len(failed),
            "pass_rate": round(100 * (1 - len(failed) / len(df)), 1) if len(df) else 100.0,
        })

        for _, row in failed.iterrows():
            exp = row[expected] if expected else None
            act = row[actual] if actual else None
            self.failures.append({
                "check": check,
                "entity": entity,
                "entity_id": int(row["id"]),
                "expected": None if exp is None or pd.isna(exp) else float(exp),
                "actual": None if act is None or pd.isna(act) else float(act),
                "difference": (None if exp is None or act is None or pd.isna(exp) or pd.isna(act)
                               else round(float(act) - float(exp), 2)),
            })


def differs(a, b):
    """True where two numeric columns differ by more than the tolerance."""
    return (a - b).abs() > TOLERANCE


# ---------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------

def run_checks(invoices, items, payments, checks):
    # Per-invoice aggregates
    items_sum = items.groupby("invoice_id")["line_total"].sum().rename("items_total")
    items_count = items.groupby("invoice_id").size().rename("items_count")
    paid_sum = payments.groupby("invoice_id")["amount"].sum().rename("payments_total")

    inv = (invoices
           .merge(items_sum, left_on="id", right_index=True, how="left")
           .merge(items_count, left_on="id", right_index=True, how="left")
           .merge(paid_sum, left_on="id", right_index=True, how="left"))
    inv[["items_total", "items_count", "payments_total"]] = (
        inv[["items_total", "items_count", "payments_total"]].fillna(0))

    inv["expected_total"] = inv["subtotal"] - inv["discount_amount"]
    inv["expected_balance"] = inv["paid_amount"] + inv["remaining_amount"]

    # 1. Invoice math
    checks.add("total_formula", "total = subtotal - discount_amount", "invoice",
               inv, differs(inv["total"], inv["expected_total"]),
               expected="expected_total", actual="total")

    checks.add("items_vs_subtotal", "sum of line totals = subtotal", "invoice",
               inv, differs(inv["items_total"], inv["subtotal"]),
               expected="subtotal", actual="items_total")

    checks.add("balance_formula", "paid_amount + remaining_amount = total", "invoice",
               inv, differs(inv["expected_balance"], inv["total"]),
               expected="total", actual="expected_balance")

    checks.add("discount_value_vs_amount", "discount_value = discount_amount (fixed type)", "invoice",
               inv, differs(inv["discount_value"], inv["discount_amount"]),
               expected="discount_value", actual="discount_amount")

    # 2. Line math
    items = items.copy()
    items["expected_line_total"] = items["quantity"] * items["unit_sale_price"]
    checks.add("line_total_formula", "line_total = quantity x unit_sale_price", "invoice_item",
               items, differs(items["line_total"], items["expected_line_total"]),
               expected="expected_line_total", actual="line_total")

    # 3. Payments vs invoice
    checks.add("payments_vs_paid_amount", "sum of payments = paid_amount", "invoice",
               inv, differs(inv["payments_total"], inv["paid_amount"]),
               expected="paid_amount", actual="payments_total")

    # 4. Status consistency
    status_bad = (
        ((inv["payment_status"] == "paid") & (inv["remaining_amount"] > TOLERANCE))
        | ((inv["payment_status"] == "unpaid") & (inv["paid_amount"] > TOLERANCE))
        | ((inv["payment_status"] == "partial")
           & ((inv["paid_amount"] <= TOLERANCE) | (inv["remaining_amount"] <= TOLERANCE)))
    )
    checks.add("payment_status_consistency", "payment_status matches the amounts", "invoice",
               inv, status_bad)

    # 5. Cancelled invoices that still hold money
    cancelled = inv["status"] == "cancelled"
    checks.add("cancelled_with_payments", "cancelled invoice still has payments (refund due)",
               "invoice", inv, cancelled & (inv["payments_total"] > TOLERANCE),
               expected=None, actual="payments_total")

    pay = payments.merge(invoices[["id", "cancelled_at"]].rename(columns={"id": "inv_id"}),
                         left_on="invoice_id", right_on="inv_id", how="left")
    checks.add("payment_after_cancellation", "payment recorded after the invoice was cancelled",
               "payment", pay, pay["cancelled_at"].notna() & (pay["paid_at"] > pay["cancelled_at"]))

    # 6. Orphans and empty invoices
    invoice_ids = set(invoices["id"])
    checks.add("item_orphan", "item points to a missing invoice", "invoice_item",
               items, ~items["invoice_id"].isin(invoice_ids))
    checks.add("payment_orphan", "payment points to a missing invoice", "payment",
               payments, ~payments["invoice_id"].isin(invoice_ids))
    checks.add("invoice_without_items", "invoice has no items", "invoice",
               inv, inv["items_count"] == 0)

    return inv


def build_derived_refunds(inv, refund_limit):
    """Cancelled invoices that still hold money = refunds the shop owes."""
    refunds = inv[(inv["status"] == "cancelled") & (inv["payments_total"] > TOLERANCE)]
    refunds = refunds[["id", "cancelled_at", "total", "payments_total"]].rename(
        columns={"id": "invoice_id", "payments_total": "refund_due"})
    refunds["approval_limit"] = refund_limit
    refunds["needs_approval"] = (refunds["refund_due"] > refund_limit) if refund_limit else None
    return refunds


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    invoices, items, payments = load_data()
    refund_limit = load_refund_limit()

    checks = CheckCollector()
    inv = run_checks(invoices, items, payments, checks)
    refunds = build_derived_refunds(inv, refund_limit)

    summary = pd.DataFrame(checks.summary)
    failures = pd.DataFrame(checks.failures,
                            columns=["check", "entity", "entity_id", "expected", "actual", "difference"])

    write_table(summary, "dq_check_summary", schema="silver")
    write_table(failures, "dq_check_failures", schema="silver")
    write_table(refunds, "derived_refunds", schema="silver")

    print("=" * 78)
    print(f"{'CHECK':30} {'ENTITY':14} {'FAILED':>8} {'CHECKED':>8} {'PASS %':>8}")
    print("=" * 78)
    for row in checks.summary:
        print(f"{row['check']:30} {row['entity']:14} {row['failed']:>8} "
              f"{row['checked']:>8} {row['pass_rate']:>8}")

    print(f"\nRefund approval limit (business rule): {refund_limit}")
    print(f"Derived refunds: {len(refunds)} invoices, total due = {refunds['refund_due'].sum():,.2f}")
    if refund_limit:
        print(f"  ...above the approval limit: {int(refunds['needs_approval'].sum())}")

    print("\nSaved: silver.dq_check_summary, silver.dq_check_failures, silver.derived_refunds")


if __name__ == "__main__":
    main()