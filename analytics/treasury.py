"""
treasury.py
App 4 engine: Treasury Reconciliation.

  1. Invoice reconciliation status: reconciled / partial / unpaid / refund_due /
     cancelled / discrepancy (from the data-quality checks), with an explanation.
  2. Daily cash position by payment method, with a running balance.
  3. Receivables aging buckets + top debtors (customer keys only, no names).
  4. Business-rule compliance (rules read from the company's own settings table).
  5. Payment method mix.
  6. Treasury movement anomalies (negative, zero or very large additions).
  7. Alerts for App 1.

Output tables (schema gold): treasury_invoice_status, treasury_daily_cash,
treasury_aging, treasury_top_debtors, treasury_compliance, treasury_method_mix,
treasury_anomalies, treasury_kpis, and rows in gold.alerts (source = 'treasury').
"""

import json

import numpy as np
import pandas as pd

from common import make_alert, read_sql, replace_alerts, write_gold

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

AGING_BINS = [-1, 7, 14, 30, float("inf")]
AGING_LABELS = ["0-7 days", "8-14 days", "15-30 days", "31+ days"]
TOP_DEBTORS = 20

STATUS_EXPLANATIONS = {
    "reconciled": ("Paid in full and all amounts agree.", "مدفوعة بالكامل وكل المبالغ متطابقة."),
    "partial":    ("Part of the amount is still owed.", "جزء من المبلغ لسه مستحق."),
    "unpaid":     ("Nothing has been paid yet.", "ماتدفعش منها حاجة لسه."),
    "cancelled":  ("Cancelled with no money received.", "ملغية ومفيش فلوس اتدفعت."),
    "refund_due": ("Cancelled but money was received: the customer is owed a refund.",
                   "ملغية واتدفع فيها فلوس: العميل ليه مرتجع."),
    "discrepancy": ("The amounts on this invoice do not agree with each other.",
                    "المبالغ في الفاتورة دي مش متطابقة مع بعض."),
}


# ---------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------

def load_data():
    sales = read_sql("""
        SELECT invoice_id, invoice_number, invoice_date, golden_customer_id, is_cancelled,
               payment_status, total_amount, paid_amount, remaining_amount,
               payments_total, payments_count, days_outstanding
        FROM gold.fct_sales
    """)
    moves = read_sql("""
        SELECT movement_id, movement_date, source, direction, amount, signed_amount,
               payment_method, category
        FROM gold.fct_cash_movements
    """)
    failures = read_sql("SELECT * FROM silver.dq_check_failures")
    refunds = read_sql("SELECT * FROM silver.derived_refunds")
    rules = read_sql("SELECT key, value FROM silver.business_rules")
    rules["value"] = rules["value"].map(lambda v: json.loads(v) if isinstance(v, str) else v)
    versions = read_sql("SELECT invoice_id FROM silver.invoice_versions")
    flagged_additions = read_sql("""
        SELECT id AS treasury_addition_id, amount, method, created_at, dq_flags
        FROM silver.treasury_additions
        WHERE dq_flags IS NOT NULL
    """)
    return sales, moves, failures, refunds, rules, versions, flagged_additions


# ---------------------------------------------------------------------
# 1. Invoice reconciliation status
# ---------------------------------------------------------------------

def invoice_status(sales, failures):
    inv_fail = (failures[failures["entity"] == "invoice"]
                .groupby("entity_id")["check"]
                .apply(lambda s: ",".join(sorted(set(s)))))
    s = sales.copy()
    s["failed_checks"] = s["invoice_id"].map(inv_fail)

    s["reconciliation_status"] = np.select(
        [s["is_cancelled"] & (s["payments_total"] > 0.01),
         s["is_cancelled"],
         s["failed_checks"].notna(),
         (s["remaining_amount"] > 0.01) & (s["paid_amount"] > 0.01),
         s["remaining_amount"] > 0.01],
        ["refund_due", "cancelled", "discrepancy", "partial", "unpaid"],
        "reconciled")
    s["explanation"] = s["reconciliation_status"].map(lambda k: STATUS_EXPLANATIONS[k][0])
    s["explanation_ar"] = s["reconciliation_status"].map(lambda k: STATUS_EXPLANATIONS[k][1])
    return s


# ---------------------------------------------------------------------
# 2. Daily cash position
# ---------------------------------------------------------------------

def daily_cash(moves):
    m = moves.copy()
    m["cash_in"] = np.where(m["direction"] == "in", m["amount"], 0.0)
    m["cash_out"] = np.where(m["direction"] == "out", m["amount"], 0.0)

    by_method = (m.groupby(["movement_date", "payment_method"])
                 .agg(cash_in=("cash_in", "sum"), cash_out=("cash_out", "sum"),
                      net=("signed_amount", "sum"))
                 .reset_index()
                 .sort_values(["payment_method", "movement_date"]))
    by_method["running_balance"] = by_method.groupby("payment_method")["net"].cumsum()

    total = (m.groupby("movement_date")
             .agg(cash_in=("cash_in", "sum"), cash_out=("cash_out", "sum"), net=("signed_amount", "sum"))
             .reset_index()
             .sort_values("movement_date"))
    total["payment_method"] = "all"
    total["running_balance"] = total["net"].cumsum()

    return pd.concat([by_method, total], ignore_index=True)


# ---------------------------------------------------------------------
# 3. Receivables aging + top debtors
# ---------------------------------------------------------------------

def aging(sales):
    open_inv = sales[~sales["is_cancelled"] & (sales["remaining_amount"] > 0.01)].copy()
    open_inv["bucket"] = pd.cut(open_inv["days_outstanding"], AGING_BINS, labels=AGING_LABELS)

    buckets = (open_inv.groupby("bucket", observed=False)
               .agg(invoices=("invoice_id", "count"), outstanding=("remaining_amount", "sum"))
               .reset_index())
    buckets["bucket"] = buckets["bucket"].astype(str)
    buckets["share_pct"] = 100 * buckets["outstanding"] / max(buckets["outstanding"].sum(), 0.01)

    debtors = (open_inv.groupby("golden_customer_id")
               .agg(invoices=("invoice_id", "count"),
                    outstanding=("remaining_amount", "sum"),
                    oldest_days=("days_outstanding", "max"))
               .reset_index()
               .rename(columns={"golden_customer_id": "customer_key"})
               .sort_values("outstanding", ascending=False)
               .head(TOP_DEBTORS))
    return open_inv, buckets, debtors


# ---------------------------------------------------------------------
# 4. Business-rule compliance
# ---------------------------------------------------------------------

def compliance(rules, sales, refunds, versions, open_inv):
    r = {row.key: row.value for row in rules.itertuples(index=False)}
    rows = []

    def add(rule, setting, status, count, detail, detail_ar):
        rows.append({"rule": rule, "setting": json.dumps(setting, ensure_ascii=False),
                     "status": status, "affected": count, "detail": detail, "detail_ar": detail_ar})

    rule = r.get("require_due_date_for_partial", {})
    partial = int((sales["payment_status"] == "partial").sum())
    if rule.get("enabled"):
        add("require_due_date_for_partial", rule, "violation" if partial else "compliant", partial,
            f"{partial} partial invoices have no due date",
            f"{partial} فاتورة مدفوعة جزئياً من غير تاريخ استحقاق")
    else:
        add("require_due_date_for_partial", rule, "compliant", 0,
            f"Rule is disabled; {partial} partial invoices without a due date are allowed",
            f"القاعدة مقفولة؛ {partial} فاتورة جزئية من غير تاريخ استحقاق مسموحة")

    max_days = r.get("max_due_days", {}).get("days")
    if max_days is not None:
        over = int((open_inv["days_outstanding"] > max_days).sum())
        add("max_due_days", r["max_due_days"], "violation" if over else "compliant", over,
            f"{over} open invoices are older than {max_days} days",
            f"{over} فاتورة مفتوحة أقدم من {max_days} يوم")

    limit = r.get("max_refund_without_approval", {}).get("amount")
    if limit is not None:
        above = int((refunds["refund_due"] > limit).sum()) if len(refunds) else 0
        add("max_refund_without_approval", r["max_refund_without_approval"],
            "violation" if above else "compliant", above,
            f"{above} refund(s) above {limit} EGP need approval and no approval is recorded",
            f"{above} مرتجع فوق {limit} جنيه محتاج موافقة ومفيش موافقة مسجلة")

    edit_rule = r.get("allow_invoice_edit_after_confirm", {})
    edited = int(versions["invoice_id"].nunique())
    allowed = edit_rule.get("enabled", True)
    add("allow_invoice_edit_after_confirm", edit_rule,
        "compliant" if allowed or edited == 0 else "violation", edited,
        f"{edited} invoices were edited after creation ({'allowed' if allowed else 'not allowed'})",
        f"{edited} فاتورة اتعدلت بعد إنشائها ({'مسموح' if allowed else 'غير مسموح'})")

    price_rule = r.get("allow_manual_price_override", {})
    add("allow_manual_price_override", price_rule, "compliant", 0,
        "Manual price changes are allowed; see App 2 for their analysis",
        "تعديل الأسعار يدوياً مسموح؛ التحليل في App 2")

    if "shipping_delay_days" in r:
        add("shipping_delay_days", r["shipping_delay_days"], "not_applicable", 0,
            "No invoice uses shipping", "مفيش فواتير بشحن")
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------
# 5-6. Method mix and anomalies
# ---------------------------------------------------------------------

def method_mix(moves):
    pay = moves[moves["source"] == "sales_payment"]
    mix = (pay.groupby("payment_method")
           .agg(payments=("movement_id", "count"), amount=("amount", "sum"))
           .reset_index())
    mix["amount_share_pct"] = 100 * mix["amount"] / mix["amount"].sum()
    return mix.sort_values("amount", ascending=False)


def anomalies(flagged_additions):
    a = flagged_additions.copy()
    a["issue"] = a["dq_flags"].str.replace("amount_", "", regex=False)
    return a


# ---------------------------------------------------------------------
# 7. Alerts
# ---------------------------------------------------------------------

def build_alerts(refunds, daily, buckets, compliance_df, anomalies_df):
    alerts = []

    for r in refunds.itertuples(index=False):
        needs = bool(r.needs_approval) if r.needs_approval is not None else False
        alerts.append(make_alert(
            "treasury", "high" if needs else "medium", "refund_due", "invoice", r.invoice_id,
            f"Refund of {r.refund_due:,.0f} EGP due on cancelled invoice {r.invoice_id}"
            + (" (above approval limit)" if needs else ""),
            f"مرتجع {r.refund_due:,.0f} جنيه مستحق على فاتورة ملغية {r.invoice_id}"
            + (" (فوق حد الموافقة)" if needs else ""),
            r.refund_due))

    overall = daily[daily["payment_method"] == "all"]
    negative_days = int((overall["running_balance"] < 0).sum())
    if negative_days:
        alerts.append(make_alert(
            "treasury", "medium", "negative_cash_balance", "treasury", None,
            f"Recorded outflows exceeded inflows on {negative_days} day(s): "
            "an opening balance or some cash-in records may be missing",
            f"الخارج زاد عن الداخل في {negative_days} يوم: غالباً رصيد افتتاحي أو حركات داخلة مش متسجلة",
            negative_days))

    old = buckets[buckets["bucket"] == "31+ days"]
    if len(old) and old["outstanding"].iloc[0] > 0:
        alerts.append(make_alert(
            "treasury", "medium", "old_receivables", "receivables", "31+ days",
            f"{old['outstanding'].iloc[0]:,.0f} EGP has been owed for more than 30 days",
            f"{old['outstanding'].iloc[0]:,.0f} جنيه مديونية عدى عليها أكتر من 30 يوم",
            old["outstanding"].iloc[0]))

    for c in compliance_df[compliance_df["status"] == "violation"].itertuples(index=False):
        alerts.append(make_alert(
            "treasury", "high", "rule_violation", "business_rule", c.rule,
            f"Business rule broken: {c.detail}", f"مخالفة قاعدة: {c.detail_ar}", c.affected))

    if len(anomalies_df):
        alerts.append(make_alert(
            "treasury", "medium", "treasury_anomalies", "treasury_addition", None,
            f"{len(anomalies_df)} treasury additions look unusual (negative, zero or very large)",
            f"{len(anomalies_df)} إضافة للخزينة شكلها غير طبيعي (سالبة أو صفر أو كبيرة جداً)",
            len(anomalies_df)))
    return alerts


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    sales, moves, failures, refunds, rules, versions, flagged = load_data()

    status = invoice_status(sales, failures)
    daily = daily_cash(moves)
    open_inv, buckets, debtors = aging(sales)
    compliance_df = compliance(rules, sales, refunds, versions, open_inv)
    mix = method_mix(moves)
    anomalies_df = anomalies(flagged)
    alerts = build_alerts(refunds, daily, buckets, compliance_df, anomalies_df)

    active = status[~status["is_cancelled"]]
    overall = daily[daily["payment_method"] == "all"]
    kpis = pd.DataFrame([{
        "invoices": len(status),
        "reconciled_pct": 100 * (active["reconciliation_status"] == "reconciled").mean(),
        "receivables_total": open_inv["remaining_amount"].sum(),
        "receivables_31_plus": buckets.loc[buckets["bucket"] == "31+ days", "outstanding"].sum(),
        "refunds_due_total": refunds["refund_due"].sum() if len(refunds) else 0.0,
        "net_cash_flow": overall["net"].sum(),
        "lowest_running_balance": overall["running_balance"].min(),
        "rule_violations": int((compliance_df["status"] == "violation").sum()),
    }])

    write_gold(status, "treasury_invoice_status")
    write_gold(daily, "treasury_daily_cash")
    write_gold(buckets, "treasury_aging")
    write_gold(debtors, "treasury_top_debtors")
    write_gold(compliance_df, "treasury_compliance")
    write_gold(mix, "treasury_method_mix")
    write_gold(anomalies_df, "treasury_anomalies")
    write_gold(kpis, "treasury_kpis")
    replace_alerts("treasury", alerts)

    # Summary (counts and statuses only)
    print("=" * 60)
    print("APP 4 - TREASURY RECONCILIATION")
    print("=" * 60)
    print("Invoice status:")
    print(status["reconciliation_status"].value_counts().to_string())
    print(f"\nReconciled (non-cancelled)  : {kpis['reconciled_pct'].iloc[0]:.1f}%")
    print("Aging (invoices per bucket) :", dict(zip(buckets["bucket"], buckets["invoices"])))
    print(f"Days with negative balance  : {int((overall['running_balance'] < 0).sum())} of {len(overall)}")
    print("\nCompliance:")
    for c in compliance_df.itertuples(index=False):
        print(f"  {c.status:15} {c.rule}")
    print(f"\nTreasury anomalies          : {len(anomalies_df)}")
    print(f"Alerts                      : {pd.Series([a['alert_type'] for a in alerts]).value_counts().to_dict()}")
    print("\nSaved 8 tables to schema gold + alerts")


if __name__ == "__main__":
    main()