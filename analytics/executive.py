"""
executive.py
App 1 engine: Executive Command Center.
Combines everything for the manager: "what happened this week, why, and what to do?"

All KPI numbers come from the SEMANTIC LAYER (same definitions as the chatbot).
"This week" = the last 7 days of data; "previous week" = the 7 days before.

  1. KPI tiles: current week vs previous week, with % change
  2. Root cause: which sales person / product category / customer type
     explains the revenue change (contribution to the total change)
  3. Net profit estimate: all revenue x gross margin % - expenses
     (assumes lines with unknown cost have the same margin as lines with known cost)
  4. Alerts summary from every engine (gold.alerts)
  5. Data quality score (how much the numbers can be trusted)
  6. AI executive brief (LLM): written ONLY from the computed facts above;
     the LLM never calculates numbers.

Output tables (schema gold): executive_kpis, executive_root_cause,
executive_alerts_summary, executive_data_quality, executive_brief.
"""

import json
import sys
from pathlib import Path
from typing import List

import numpy as np
import ollama
import pandas as pd
from pydantic import BaseModel

sys.path.append(str(Path(__file__).resolve().parents[1] / "semantic"))
from semantic_layer import query_metric  # noqa: E402

from common import read_sql, write_gold  # noqa: E402

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

USE_LLM = True
LLM_MODEL = "qwen3.5:4b"

# Metrics shown as KPI tiles (period-based)
KPI_METRICS = ["revenue", "orders", "average_order_value", "collection_rate_pct",
               "cancellation_rate_pct", "discount_total", "active_customers",
               "gross_margin_pct", "cost_coverage_pct", "expenses", "net_cash_flow"]

LABELS_AR = {
    "revenue": "الإيرادات", "orders": "عدد الفواتير", "average_order_value": "متوسط الفاتورة",
    "collection_rate_pct": "نسبة التحصيل", "cancellation_rate_pct": "نسبة الإلغاء",
    "discount_total": "الخصومات", "active_customers": "العملاء النشطين",
    "gross_margin_pct": "هامش الربح", "cost_coverage_pct": "تغطية التكلفة",
    "expenses": "المصاريف", "net_cash_flow": "صافي التدفق النقدي",
    "outstanding": "المديونيات الحالية",
    "net_profit_estimate": "صافي الربح التقديري (بافتراض نفس الهامش)",
}


# ---------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------

def periods():
    as_of = pd.Timestamp(read_sql("SELECT max(invoice_date) AS d FROM gold.fct_sales")["d"].iloc[0])
    current = (as_of - pd.Timedelta(days=6), as_of)
    previous = (as_of - pd.Timedelta(days=13), as_of - pd.Timedelta(days=7))
    return as_of, current, previous


def metric_value(metric, start=None, end=None):
    v = query_metric(metric, start=start, end=end)[metric].iloc[0]
    return None if pd.isna(v) else float(v)


# ---------------------------------------------------------------------
# 1. KPI tiles
# ---------------------------------------------------------------------

def net_profit(start, end):
    """
    estimated gross profit = ALL revenue x gross margin % (margin measured on known-cost lines)
    net profit estimate    = estimated gross profit - expenses
    """
    revenue = metric_value("revenue", start, end) or 0.0
    margin = metric_value("gross_margin_pct", start, end)
    expenses = metric_value("expenses", start, end) or 0.0
    if margin is None:
        return None
    return revenue * margin / 100 - expenses


def kpi_tiles(current, previous):
    cur_s, cur_e = current[0].date(), current[1].date()
    prev_s, prev_e = previous[0].date(), previous[1].date()

    rows = []
    for m in KPI_METRICS:
        rows.append({"metric": m, "label_ar": LABELS_AR[m],
                     "current": metric_value(m, cur_s, cur_e),
                     "previous": metric_value(m, prev_s, prev_e)})

    rows.append({"metric": "net_profit_estimate", "label_ar": LABELS_AR["net_profit_estimate"],
                 "current": net_profit(cur_s, cur_e),
                 "previous": net_profit(prev_s, prev_e)})

    # Point-in-time figure (not a weekly flow) -> no previous week to compare
    rows.append({"metric": "outstanding", "label_ar": LABELS_AR["outstanding"],
                 "current": metric_value("outstanding"), "previous": None})

    k = pd.DataFrame(rows)
    # Empty change when last week was 0 (cannot divide by zero) or for point-in-time figures
    k["change_pct"] = np.where(
        k["previous"].notna() & (k["previous"].abs() > 1e-9),
        100 * (k["current"] - k["previous"]) / k["previous"].abs(), np.nan)
    return k


# ---------------------------------------------------------------------
# 2. Root cause of the revenue change
# ---------------------------------------------------------------------

def contribution(metric, dimension, current, previous, names=None):
    cur = query_metric(metric, group_by=[dimension], start=current[0].date(), end=current[1].date())
    prev = query_metric(metric, group_by=[dimension], start=previous[0].date(), end=previous[1].date())
    df = (cur.rename(columns={metric: "current"})
          .merge(prev.rename(columns={metric: "previous"}), on=dimension, how="outer")
          .fillna({"current": 0, "previous": 0}))
    df["delta"] = df["current"] - df["previous"]
    total = df["delta"].sum()
    df["share_of_change_pct"] = 100 * df["delta"] / total if abs(total) > 1e-9 else np.nan
    df["dimension"] = dimension
    df["value"] = df[dimension].astype(str)
    if names is not None:
        df["value"] = df[dimension].map(names).fillna(df["value"])
    return df[["dimension", "value", "previous", "current", "delta", "share_of_change_pct"]]


def new_vs_returning(current, previous):
    sales = read_sql("""
        SELECT s.invoice_date, s.total_amount, c.first_order_date
        FROM gold.fct_sales s
        JOIN gold.dim_customers c ON c.customer_key = s.golden_customer_id
        WHERE NOT s.is_cancelled AND NOT s.is_placeholder_customer
    """)
    sales["invoice_date"] = pd.to_datetime(sales["invoice_date"])
    sales["first_order_date"] = pd.to_datetime(sales["first_order_date"])

    rows = []
    for label, (s, e) in [("current", current), ("previous", previous)]:
        window = sales[(sales["invoice_date"] >= s) & (sales["invoice_date"] <= e)]
        is_new = window["first_order_date"] >= s
        rows.append({"period": label,
                     "new customers": window.loc[is_new, "total_amount"].sum(),
                     "returning customers": window.loc[~is_new, "total_amount"].sum()})
    p = pd.DataFrame(rows).set_index("period").T.reset_index().rename(columns={"index": "value"})
    p["delta"] = p["current"] - p["previous"]
    total = p["delta"].sum()
    p["share_of_change_pct"] = 100 * p["delta"] / total if abs(total) > 1e-9 else np.nan
    p["dimension"] = "customer_type"
    return p[["dimension", "value", "previous", "current", "delta", "share_of_change_pct"]]


def root_cause(current, previous):
    people = read_sql("SELECT sales_person_id, sales_person_name FROM gold.dim_sales_people")
    names = dict(zip(people["sales_person_id"], people["sales_person_name"]))
    parts = [
        contribution("revenue", "sales_person_id", current, previous, names),
        contribution("item_revenue", "product_category", current, previous),
        new_vs_returning(current, previous),
    ]
    rc = pd.concat(parts, ignore_index=True)
    rc["abs_delta"] = rc["delta"].abs()
    return rc.sort_values(["dimension", "abs_delta"], ascending=[True, False]).drop(columns="abs_delta")


# ---------------------------------------------------------------------
# 3. Alerts summary
# ---------------------------------------------------------------------

def alerts_summary():
    alerts = read_sql("SELECT * FROM gold.alerts")
    summary = alerts.groupby(["source", "severity"]).size().rename("alerts").reset_index()
    order = {"high": 0, "medium": 1, "info": 2}
    top = (alerts.assign(rank=alerts["severity"].map(order))
           .sort_values(["rank", "metric_value"], ascending=[True, False]).head(5))
    return alerts, summary, top


# ---------------------------------------------------------------------
# 4. Data quality score
# ---------------------------------------------------------------------

def data_quality():
    checks = read_sql("SELECT avg(pass_rate) AS v FROM silver.dq_check_summary")["v"].iloc[0]
    linked = read_sql("""
        SELECT 100.0 * avg((product_id IS NOT NULL)::int) AS v
        FROM gold.fct_invoice_items WHERE NOT is_cancelled
    """)["v"].iloc[0]
    named = read_sql("""
        SELECT 100.0 * avg((name_type <> 'no_name')::int) AS v FROM staging.stg_customers
    """)["v"].iloc[0]
    cost = metric_value("cost_coverage_pct")

    parts = pd.DataFrame([
        {"component": "financial_checks_pass_rate", "label_ar": "نجاح الفحوصات المالية", "score": checks},
        {"component": "invoice_lines_linked_to_catalog", "label_ar": "البنود المربوطة بالكتالوج", "score": linked},
        {"component": "revenue_with_known_cost", "label_ar": "الإيرادات معروفة التكلفة", "score": cost},
        {"component": "customers_with_a_name", "label_ar": "العملاء اللي ليهم اسم", "score": named},
    ])
    parts["score"] = parts["score"].astype(float)
    return parts, float(parts["score"].mean())


# ---------------------------------------------------------------------
# 5. AI executive brief (facts in, words out)
# ---------------------------------------------------------------------

class Brief(BaseModel):
    headline_ar: str
    summary_ar: str
    actions_ar: List[str]


BRIEF_PROMPT = """You write a short weekly brief for the owner of an Egyptian retail shop.
Use ONLY the facts in the JSON below. Do not calculate new numbers and do not invent causes.
Write in clear Arabic (Egyptian business tone).
Note: the net profit is an ESTIMATE that assumes products with unknown cost have the same margin.

FACTS:
{facts}

Return JSON with:
- headline_ar: one sentence with the most important point of the week
- summary_ar: 3-4 sentences covering sales, the main driver of the change, cash and risks
- actions_ar: exactly 3 short, concrete actions for next week
Answer with JSON only."""


def round_floats(obj):
    if isinstance(obj, float):
        return round(obj, 1)
    if isinstance(obj, dict):
        return {k: round_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [round_floats(v) for v in obj]
    return obj


def build_facts(as_of, kpis, rc, top_alerts, dq_overall):
    forecast = read_sql("SELECT * FROM gold.forecast_kpis WHERE series = 'revenue'").iloc[0]
    cust = read_sql("SELECT * FROM gold.customers_kpis").iloc[0]
    drivers = rc.reindex(rc["delta"].abs().sort_values(ascending=False).index).head(3)
    return round_floats({
        "week_ending": str(as_of.date()),
        "kpis_this_week_vs_last_week": [
            {"kpi": r.label_ar, "this_week": r.current, "last_week": r.previous,
             "change_pct": None if pd.isna(r.change_pct) else r.change_pct}
            for r in kpis.itertuples(index=False)],
        "biggest_drivers_of_revenue_change": [
            {"dimension": r.dimension, "value": r.value, "change_egp": r.delta}
            for r in drivers.itertuples(index=False)],
        "next_7_days_revenue_forecast_change_pct": float(forecast["next_7_days_change_pct"]),
        "forecast_error_wape_pct": float(forecast["wape_pct"]),
        "customer_repeat_rate_pct": float(cust["repeat_rate_pct"]),
        "top_alerts": [a.title_ar for a in top_alerts.itertuples(index=False)],
        "data_quality_score_pct": dq_overall,
    })


def write_brief(facts):
    if not USE_LLM:
        return Brief(headline_ar="", summary_ar="", actions_ar=[])
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": BRIEF_PROMPT.format(
            facts=json.dumps(facts, ensure_ascii=False, indent=1))}],
        format=Brief.model_json_schema(),
        options={"temperature": 0.2, "num_ctx": 4096, "num_predict": 700},
        think=False)
    return Brief.model_validate_json(response["message"]["content"])


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    as_of, current, previous = periods()
    kpis = kpi_tiles(current, previous)
    rc = root_cause(current, previous)
    alerts, alert_summary, top_alerts = alerts_summary()
    dq_parts, dq_overall = data_quality()

    facts = build_facts(as_of, kpis, rc, top_alerts, dq_overall)
    print("Writing the executive brief..." if USE_LLM else "Brief skipped (USE_LLM = False)")
    try:
        brief = write_brief(facts)
    except Exception as error:
        print(f"  brief FAILED: {str(error)[:100]}")
        brief = Brief(headline_ar="", summary_ar="", actions_ar=[])

    brief_df = pd.DataFrame([{
        "week_ending": as_of.date(),
        "headline_ar": brief.headline_ar,
        "summary_ar": brief.summary_ar,
        "actions_ar": json.dumps(brief.actions_ar, ensure_ascii=False),
        "facts_json": json.dumps(facts, ensure_ascii=False),
        "model": LLM_MODEL if USE_LLM else None,
        "created_at": pd.Timestamp.now(),
    }])

    kpis.insert(0, "week_ending", as_of.date())
    write_gold(kpis, "executive_kpis")
    write_gold(rc, "executive_root_cause")
    write_gold(alert_summary, "executive_alerts_summary")
    write_gold(dq_parts.assign(overall_score=dq_overall), "executive_data_quality")
    write_gold(brief_df, "executive_brief")

    # Summary (percent changes, signs and counts only)
    print("\n" + "=" * 60)
    print(f"APP 1 - EXECUTIVE COMMAND CENTER (week ending {as_of.date()})")
    print("=" * 60)
    print(f"{'KPI':26} {'change vs last week':>20} {'value < 0?':>12}")
    for r in kpis.itertuples(index=False):
        change = "n/a" if pd.isna(r.change_pct) else f"{r.change_pct:+.1f}%"
        negative = "yes" if (r.current is not None and r.current < 0) else "no"
        print(f"  {r.metric:24} {change:>20} {negative:>12}")
    print(f"\nRoot-cause rows    : {len(rc)} across {rc['dimension'].nunique()} dimensions")
    print(f"Alerts             : {alerts['severity'].value_counts().to_dict()}")
    print(f"Data quality score : {dq_overall:.1f}%")
    print(f"Brief written      : {'yes' if brief.headline_ar else 'no'}")
    print("\nSaved 5 tables to schema gold")


if __name__ == "__main__":
    main()