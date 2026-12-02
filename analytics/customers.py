"""
customers.py
App 3 engine: Customer 360 & Retention.

Works on REAL customers only (golden id after duplicate merging, placeholders excluded).
"Today" = the last invoice date in the data.

  1. RFM per customer. 90% of customers ordered once, so classic quintiles break.
     Instead: Recency and Monetary in thirds (by rank), Frequency in fixed bins
     (1 order / 2 orders / 3+ orders).
  2. Segments from RFM rules (easy to explain), plus one key-account outlier group.
  3. Personas (LLM): a name, description and recommended action per segment,
     written from AGGREGATED segment statistics only (no customer data in the prompt).
  4. Weekly cohorts: share of each first-order week that ordered again in later weeks.
  5. Repeat analysis: days to second order, repeat rate by first-purchase category.
  6. Alerts: high-value customers who stopped ordering.

Output tables (schema gold): customers_rfm, customers_segments, customers_cohorts,
customers_repeat_by_category, customers_kpis, and rows in gold.alerts (source = 'customers').
"""

import numpy as np
import ollama
import pandas as pd
from pydantic import BaseModel

from common import make_alert, read_sql, replace_alerts, write_gold

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

USE_LLM = True                 # False = skip personas (no AI, runs in seconds)
LLM_MODEL = "qwen3.5:4b"
OUTLIER_IQR_FACTOR = 3         # orders above Q3 + 3*IQR -> key account

SEGMENT_LABELS_AR = {
    "key_account":       "عميل رئيسي",
    "loyal_active":      "عملاء أوفياء نشطين",
    "loyal_at_risk":     "عملاء أوفياء معرضين للفقد",
    "new_high_value":    "عملاء جدد بقيمة عالية",
    "new":               "عملاء جدد",
    "one_time_cooling":  "اشتروا مرة وبدأوا يبعدوا",
    "lost_high_value":   "عملاء قيمة عالية مفقودين",
    "lost":              "عملاء مفقودين",
}


# ---------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------

def load_data():
    customers = read_sql("""
        SELECT customer_key, orders, revenue, outstanding, first_order_date, last_order_date
        FROM gold.dim_customers
        WHERE NOT is_placeholder AND orders > 0
    """)
    invoices = read_sql("""
        SELECT invoice_id, golden_customer_id AS customer_key, invoice_date, total_amount
        FROM gold.fct_sales
        WHERE NOT is_cancelled AND NOT is_placeholder_customer
    """)
    lines = read_sql("""
        SELECT invoice_id, product_category, line_revenue
        FROM gold.fct_invoice_items
        WHERE NOT is_cancelled
    """)
    as_of = read_sql("SELECT max(invoice_date) AS d FROM gold.fct_sales")["d"].iloc[0]
    return customers, invoices, lines, pd.Timestamp(as_of)


# ---------------------------------------------------------------------
# 1-2. RFM and segments
# ---------------------------------------------------------------------

def thirds(values, high_is_good=True):
    """Score 1-3 by rank (rank avoids errors when many values are equal)."""
    labels = [1, 2, 3] if high_is_good else [3, 2, 1]
    return pd.qcut(values.rank(method="first"), 3, labels=labels).astype(int)


def assign_segment(r):
    if r.is_key_account:
        return "key_account"
    if r.f_score >= 2:
        return "loyal_active" if r.r_score == 3 else "loyal_at_risk"
    if r.r_score == 3:
        return "new_high_value" if r.m_score == 3 else "new"
    if r.r_score == 2:
        return "one_time_cooling"
    return "lost_high_value" if r.m_score == 3 else "lost"


def build_rfm(customers, as_of):
    rfm = customers.copy()
    rfm["recency_days"] = (as_of - pd.to_datetime(rfm["last_order_date"])).dt.days
    rfm["avg_order_value"] = rfm["revenue"] / rfm["orders"]

    q1, q3 = rfm["orders"].quantile([0.25, 0.75])
    rfm["is_key_account"] = rfm["orders"] > q3 + OUTLIER_IQR_FACTOR * max(q3 - q1, 1)

    rfm["r_score"] = thirds(rfm["recency_days"], high_is_good=False)
    rfm["f_score"] = np.select([rfm["orders"] >= 3, rfm["orders"] == 2], [3, 2], 1)
    rfm["m_score"] = thirds(rfm["revenue"])
    rfm["rfm_code"] = (rfm["r_score"].astype(str) + rfm["f_score"].astype(str)
                       + rfm["m_score"].astype(str))
    rfm["segment"] = rfm.apply(assign_segment, axis=1)
    rfm["segment_ar"] = rfm["segment"].map(SEGMENT_LABELS_AR)
    return rfm


# ---------------------------------------------------------------------
# 3. Personas (LLM on aggregated statistics only)
# ---------------------------------------------------------------------

class Persona(BaseModel):
    persona_ar: str
    description_ar: str
    recommended_action_ar: str


PERSONA_PROMPT = """You are a retail marketing analyst for an Egyptian shop.
Here are AGGREGATED statistics for one customer segment:

- Segment code: {segment}
- Customers: {customers} ({share:.0f}% of all customers)
- Average orders per customer: {avg_orders:.1f}
- Average revenue per customer: {avg_revenue:,.0f} EGP
- Average days since last order: {avg_recency:.0f}
- Most common first-purchase category: {top_category}

Write in Arabic (Egyptian business tone):
- persona_ar: a short memorable name for this group (2-4 words)
- description_ar: one sentence describing who they are
- recommended_action_ar: one concrete marketing action for the shop
Answer with JSON only."""


def segment_summary(rfm, first_categories):
    rfm = rfm.merge(first_categories, on="customer_key", how="left")
    summary = (rfm.groupby("segment")
               .agg(customers=("customer_key", "count"),
                    avg_orders=("orders", "mean"),
                    avg_revenue=("revenue", "mean"),
                    total_revenue=("revenue", "sum"),
                    avg_recency_days=("recency_days", "mean"),
                    top_first_category=("first_category",
                                        lambda s: s.mode().iat[0] if s.notna().any() else "unknown"))
               .reset_index())
    summary["share_pct"] = 100 * summary["customers"] / summary["customers"].sum()
    summary["revenue_share_pct"] = 100 * summary["total_revenue"] / summary["total_revenue"].sum()
    summary["segment_ar"] = summary["segment"].map(SEGMENT_LABELS_AR)
    return summary


def add_personas(summary):
    personas = []
    for s in summary.itertuples(index=False):
        if not USE_LLM:
            personas.append(Persona(persona_ar=s.segment_ar, description_ar="", recommended_action_ar=""))
            continue
        prompt = PERSONA_PROMPT.format(
            segment=s.segment, customers=s.customers, share=s.share_pct, avg_orders=s.avg_orders,
            avg_revenue=s.avg_revenue, avg_recency=s.avg_recency_days, top_category=s.top_first_category)
        try:
            response = ollama.chat(
                model=LLM_MODEL, messages=[{"role": "user", "content": prompt}],
                format=Persona.model_json_schema(),
                options={"temperature": 0.3, "num_ctx": 2048, "num_predict": 300}, think=False)
            personas.append(Persona.model_validate_json(response["message"]["content"]))
            print(f"  persona written for: {s.segment}")
        except Exception as error:
            print(f"  persona FAILED for {s.segment}: {str(error)[:100]}")
            personas.append(Persona(persona_ar=s.segment_ar, description_ar="", recommended_action_ar=""))

    summary["persona_ar"] = [p.persona_ar for p in personas]
    summary["description_ar"] = [p.description_ar for p in personas]
    summary["recommended_action_ar"] = [p.recommended_action_ar for p in personas]
    return summary


# ---------------------------------------------------------------------
# 4. Weekly cohorts
# ---------------------------------------------------------------------

def weekly_cohorts(invoices):
    inv = invoices.copy()
    inv["week"] = pd.to_datetime(inv["invoice_date"]).dt.to_period("W").dt.start_time
    first_week = inv.groupby("customer_key")["week"].min().rename("cohort_week")
    inv = inv.join(first_week, on="customer_key")
    inv["week_offset"] = ((inv["week"] - inv["cohort_week"]).dt.days // 7).astype(int)

    active = inv.groupby(["cohort_week", "week_offset"])["customer_key"].nunique().rename("customers")
    cohort_size = active.xs(0, level="week_offset").rename("cohort_size")
    cohorts = active.reset_index().join(cohort_size, on="cohort_week")
    cohorts["retention_pct"] = 100 * cohorts["customers"] / cohorts["cohort_size"]
    return cohorts


# ---------------------------------------------------------------------
# 5. Repeat analysis
# ---------------------------------------------------------------------

def first_purchase_categories(invoices, lines):
    """Category of the biggest line on each customer's first invoice."""
    first_inv = (invoices.sort_values(["invoice_date", "invoice_id"])
                 .groupby("customer_key").head(1)[["customer_key", "invoice_id"]])
    top_line = (lines.sort_values("line_revenue", ascending=False)
                .groupby("invoice_id").head(1)[["invoice_id", "product_category"]])
    return (first_inv.merge(top_line, on="invoice_id", how="left")
            .rename(columns={"product_category": "first_category"})[["customer_key", "first_category"]])


def repeat_analysis(rfm, invoices, first_categories):
    ordered = invoices.sort_values(["customer_key", "invoice_date"])
    ordered["order_no"] = ordered.groupby("customer_key").cumcount() + 1
    firsts = ordered[ordered["order_no"] == 1].set_index("customer_key")["invoice_date"]
    seconds = ordered[ordered["order_no"] == 2].set_index("customer_key")["invoice_date"]
    days_to_second = (pd.to_datetime(seconds) - pd.to_datetime(firsts.loc[seconds.index])).dt.days

    by_cat = rfm[["customer_key", "orders"]].merge(first_categories, on="customer_key", how="left")
    by_cat["first_category"] = by_cat["first_category"].fillna("unknown")
    by_cat["is_repeat"] = by_cat["orders"] >= 2
    repeat_by_category = (by_cat.groupby("first_category")
                          .agg(customers=("customer_key", "count"), repeat_customers=("is_repeat", "sum"))
                          .reset_index())
    repeat_by_category["repeat_rate_pct"] = (100 * repeat_by_category["repeat_customers"]
                                             / repeat_by_category["customers"])
    return days_to_second, repeat_by_category.sort_values("customers", ascending=False)


# ---------------------------------------------------------------------
# 6. Alerts
# ---------------------------------------------------------------------

def build_alerts(rfm):
    alerts = []
    lost_hv = rfm[rfm["segment"] == "lost_high_value"]
    if len(lost_hv):
        alerts.append(make_alert(
            "customers", "medium", "high_value_customers_lost", "segment", "lost_high_value",
            f"{len(lost_hv)} high-value customers have not ordered for "
            f"{lost_hv['recency_days'].min()}+ days ({lost_hv['revenue'].sum():,.0f} EGP past revenue)",
            f"{len(lost_hv)} عميل بقيمة عالية ماطلبوش من {lost_hv['recency_days'].min()}+ يوم",
            len(lost_hv)))
    at_risk = rfm[rfm["segment"] == "loyal_at_risk"]
    if len(at_risk):
        alerts.append(make_alert(
            "customers", "medium", "loyal_customers_at_risk", "segment", "loyal_at_risk",
            f"{len(at_risk)} repeat customers are slowing down",
            f"{len(at_risk)} عميل متكرر بدأوا يبعدوا", len(at_risk)))
    for k in rfm[rfm["is_key_account"]].itertuples(index=False):
        alerts.append(make_alert(
            "customers", "info", "key_account", "customer", k.customer_key,
            f"Key account: {k.orders} orders, analysed separately from averages",
            f"عميل رئيسي: {k.orders} طلب، بيتحلل لوحده بعيد عن المتوسطات", k.orders))
    return alerts


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    customers, invoices, lines, as_of = load_data()

    rfm = build_rfm(customers, as_of)
    first_categories = first_purchase_categories(invoices, lines)
    print("Writing segment personas..." if USE_LLM else "Personas skipped (USE_LLM = False)")
    segments = add_personas(segment_summary(rfm, first_categories))
    cohorts = weekly_cohorts(invoices)
    days_to_second, repeat_by_category = repeat_analysis(rfm, invoices, first_categories)

    regular = rfm[~rfm["is_key_account"]]
    kpis = pd.DataFrame([{
        "as_of_date": as_of.date(),
        "real_customers": len(rfm),
        "repeat_customers": int((rfm["orders"] >= 2).sum()),
        "repeat_rate_pct": 100 * (rfm["orders"] >= 2).mean(),
        "median_days_to_second_order": float(days_to_second.median()) if len(days_to_second) else None,
        "avg_orders_per_customer": regular["orders"].mean(),
        "avg_revenue_per_customer": regular["revenue"].mean(),
        "key_accounts": int(rfm["is_key_account"].sum()),
    }])

    write_gold(rfm.drop(columns=["first_order_date"]).assign(first_order_date=rfm["first_order_date"]),
               "customers_rfm")
    write_gold(segments, "customers_segments")
    write_gold(cohorts, "customers_cohorts")
    write_gold(repeat_by_category, "customers_repeat_by_category")
    write_gold(kpis, "customers_kpis")
    replace_alerts("customers", build_alerts(rfm))

    # Summary (counts and shares only)
    k = kpis.iloc[0]
    print("\n" + "=" * 60)
    print("APP 3 - CUSTOMER 360 & RETENTION")
    print("=" * 60)
    print(f"Real customers          : {k.real_customers}  (key accounts: {k.key_accounts})")
    print(f"Repeat rate             : {k.repeat_rate_pct:.1f}%")
    print(f"Median days to 2nd order: {k.median_days_to_second_order}")
    print("\nSegments (customers / share %):")
    for s in segments.sort_values("customers", ascending=False).itertuples(index=False):
        print(f"  {s.segment:18} {s.customers:>4}  {s.share_pct:5.1f}%")
    print(f"\nCohorts                 : {cohorts['cohort_week'].nunique()} weekly cohorts")
    print(f"Categories in repeat analysis: {len(repeat_by_category)}")
    print("\nSaved 5 tables to schema gold + alerts")


if __name__ == "__main__":
    main()