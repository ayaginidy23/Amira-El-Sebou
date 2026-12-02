"""
test_semantic.py
Smoke test for the semantic layer. Prints aggregated numbers only.
"""

import pandas as pd
from sqlalchemy import text

from semantic_layer import ENGINE, SemanticError, list_metrics, query_metric

pd.set_option("display.width", 140)

print(f"Metrics defined: {len(list_metrics())}\n")

print("1) Headline KPIs")
print(query_metric(["revenue", "orders", "average_order_value",
                    "collection_rate_pct", "cancellation_rate_pct"]).round(1).to_string(index=False))

print("\n2) Revenue by week")
print(query_metric(["revenue", "orders"], group_by=["week"]).round(0).to_string(index=False))

print("\n3) Margin by product category (top 6 by units)")
print(query_metric(["units_sold", "gross_margin_pct", "cost_coverage_pct"],
                   group_by=["product_category"], order_by="units_sold", limit=6)
      .round(1).to_string(index=False))

print("\n4) Cash by source")
print(query_metric(["cash_in", "cash_out", "net_cash_flow"],
                   group_by=["source"]).round(0).to_string(index=False))

print("\n5) Consistency check: semantic layer vs direct SQL")
semantic = float(query_metric("revenue")["revenue"].iloc[0])
with ENGINE.connect() as conn:
    direct = float(conn.execute(text(
        "SELECT sum(total_amount) FROM gold.fct_sales WHERE NOT is_cancelled")).scalar())
print(f"   semantic = {semantic:,.2f} | direct = {direct:,.2f} | match = {abs(semantic - direct) < 0.01}")

print("\n6) Safety check: unknown metric is rejected")
try:
    query_metric("revenue; DROP TABLE gold.fct_sales")
except SemanticError as error:
    print(f"   rejected as expected: {str(error)[:70]}...")