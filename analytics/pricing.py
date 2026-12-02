"""
pricing.py
App 2 engine: Product Pricing & Profitability.

Computes, from gold.fct_invoice_items (cancelled invoices excluded):
  1. product metrics : revenue, margin (known-cost lines only), price realization,
                       ABC class, product matrix quadrant
  2. category metrics
  3. price changes   : lines sold at a price different from the original price,
                       by reason category (AI) and sales person
  4. revenue waterfall: catalog value -> price changes -> unlinked lines ->
                       line revenue -> invoice discounts -> net revenue
  5. bundles         : product pairs bought together (count, lift)
  6. unlinked names  : products sold but missing from the catalog
  7. alerts          : below-cost sales, low price realization, changes without reason

Output tables (schema gold): pricing_product_metrics, pricing_category_metrics,
pricing_price_changes, pricing_waterfall, pricing_bundles, pricing_unlinked_products,
and rows in gold.alerts (source = 'pricing').
"""

from itertools import combinations

import numpy as np
import pandas as pd

from common import make_alert, read_sql, replace_alerts, write_gold

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

ABC_A = 0.80              # products making the first 80% of revenue  -> class A
ABC_B = 0.95              # next 15%                                   -> class B, rest -> C
CATALOG_GAP = 2.0         # catalog price under half or over double the typical price -> suspicious
BELOW_TYPICAL = 0.85      # product sold on average below 85% of its own typical price -> alert
MIN_LINES_FOR_ALERT = 3   # ignore products with too few lines for price alerts
MIN_PAIR_COUNT = 2        # a pair must appear on at least 2 invoices
TOP_PAIRS = 30


# ---------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------

def load_lines():
    return read_sql("""
        SELECT invoice_id, invoice_item_id, invoice_date, sales_person_id,
               product_id, catalog_product_name, product_category, product_category_ar,
               written_product_name, product_link_method,
               quantity, unit_sale_price, unit_cost_price,
               line_revenue, line_cost, line_gross_profit,
               catalog_sale_price, price_realization, is_below_cost,
               price_override_reason, price_override_category, price_review_original_price
        FROM gold.fct_invoice_items
        WHERE NOT is_cancelled
    """)


# ---------------------------------------------------------------------
# 1. Product metrics
# ---------------------------------------------------------------------

def product_metrics(lines):
    linked = lines[lines["product_id"].notna()].copy()
    linked["revenue_known_cost"] = np.where(linked["line_cost"].notna(), linked["line_revenue"], 0.0)

    # Compare every sale with the product's own typical (median) selling price
    linked["typical_price"] = linked.groupby("product_id")["unit_sale_price"].transform("median")
    linked["price_vs_typical"] = np.where(linked["typical_price"] > 0,
                                          linked["unit_sale_price"] / linked["typical_price"], np.nan)

    m = (linked
         .groupby(["product_id", "catalog_product_name", "product_category", "product_category_ar"],
                  dropna=False)
         .agg(lines=("invoice_item_id", "count"),
              invoices=("invoice_id", "nunique"),
              units=("quantity", "sum"),
              revenue=("line_revenue", "sum"),
              revenue_known_cost=("revenue_known_cost", "sum"),
              known_cost=("line_cost", "sum"),
              gross_profit=("line_gross_profit", "sum"),
              avg_sale_price=("unit_sale_price", "mean"),
              median_sale_price=("unit_sale_price", "median"),
              catalog_price=("catalog_sale_price", "first"),
              price_realization=("price_realization", "median"),
              price_vs_typical=("price_vs_typical", "mean"),
              below_cost_lines=("is_below_cost", "sum"))
         .reset_index())

    m["margin_pct"] = np.where(m["revenue_known_cost"] > 0,
                               100 * m["gross_profit"] / m["revenue_known_cost"], np.nan)
    m["cost_coverage_pct"] = np.where(m["revenue"] > 0,
                                      100 * m["revenue_known_cost"] / m["revenue"], np.nan)

    # Catalog price quality: far from the real selling price -> not a usable reference
    m["catalog_vs_typical_pct"] = np.where(
        (m["catalog_price"] > 0) & (m["median_sale_price"] > 0),
        100 * m["catalog_price"] / m["median_sale_price"], np.nan)
    m["catalog_price_suspicious"] = ((m["catalog_vs_typical_pct"] < 100 / CATALOG_GAP)
                                     | (m["catalog_vs_typical_pct"] > 100 * CATALOG_GAP))
    m.loc[m["catalog_price_suspicious"], "price_realization"] = np.nan

    # ABC: rank by revenue; a product is A if the share BEFORE it is still under 80%
    m = m.sort_values("revenue", ascending=False).reset_index(drop=True)
    total = m["revenue"].sum()
    share_before = (m["revenue"].cumsum() - m["revenue"]) / total
    m["revenue_share_pct"] = 100 * m["revenue"] / total
    m["abc_class"] = np.select([share_before < ABC_A, share_before < ABC_B], ["A", "B"], "C")

    # Product matrix: volume vs margin, split at the medians
    valid = m["margin_pct"].notna() & (m["units"] > 0)
    med_units = m.loc[valid, "units"].median()
    med_margin = m.loc[valid, "margin_pct"].median()
    high_vol = m["units"] >= med_units
    high_mar = m["margin_pct"] >= med_margin
    m["matrix_quadrant"] = np.where(
        ~valid, "unknown_margin",
        np.select([high_vol & high_mar, high_vol & ~high_mar, ~high_vol & high_mar],
                  ["star", "volume_driver", "niche_profit"], "review"))
    return m

# ---------------------------------------------------------------------
# 2. Category metrics
# ---------------------------------------------------------------------

def category_metrics(products, lines):
    c = (products.groupby(["product_category", "product_category_ar"], dropna=False)
         .agg(products=("product_id", "count"),
              units=("units", "sum"),
              revenue=("revenue", "sum"),
              revenue_known_cost=("revenue_known_cost", "sum"),
              gross_profit=("gross_profit", "sum"))
         .reset_index())

    unlinked = lines[lines["product_id"].isna()]
    if len(unlinked):
        c = pd.concat([c, pd.DataFrame([{
            "product_category": "unlinked", "product_category_ar": "غير مربوط بالكتالوج",
            "products": unlinked["written_product_name"].nunique(),
            "units": unlinked["quantity"].sum(), "revenue": unlinked["line_revenue"].sum(),
            "revenue_known_cost": 0.0, "gross_profit": 0.0}])], ignore_index=True)

    c["margin_pct"] = np.where(c["revenue_known_cost"] > 0,
                               100 * c["gross_profit"] / c["revenue_known_cost"], np.nan)
    c["revenue_share_pct"] = 100 * c["revenue"] / c["revenue"].sum()
    return c.sort_values("revenue", ascending=False)


# ---------------------------------------------------------------------
# 3. Price changes
# ---------------------------------------------------------------------

def price_changes(lines):
    ch = lines[lines["price_review_original_price"].notna()
               & (lines["price_review_original_price"] > 0)].copy()
    ch = ch[(ch["unit_sale_price"] - ch["price_review_original_price"]).abs() > 0.01]
    ch["price_change_pct"] = (100 * (ch["unit_sale_price"] - ch["price_review_original_price"])
                              / ch["price_review_original_price"])
    ch["revenue_effect"] = (ch["unit_sale_price"] - ch["price_review_original_price"]) * ch["quantity"]
    # No category: either no reason was written at all, or the AI could not classify it
    fallback = pd.Series(
        np.where(ch["price_override_reason"].isna(), "no_reason_given", "uncategorized"),
        index=ch.index)
    ch["reason_category"] = ch["price_override_category"].fillna(fallback)

    summary = (ch.groupby(["reason_category", "sales_person_id"], dropna=False)
               .agg(lines=("invoice_item_id", "count"),
                    avg_price_change_pct=("price_change_pct", "mean"),
                    revenue_effect=("revenue_effect", "sum"))
               .reset_index())
    return ch, summary


# ---------------------------------------------------------------------
# 4. Revenue waterfall
# ---------------------------------------------------------------------

def waterfall(lines):
    with_catalog = lines[lines["catalog_sale_price"].notna()]
    catalog_value = (with_catalog["quantity"] * with_catalog["catalog_sale_price"]).sum()
    price_adjust = with_catalog["line_revenue"].sum() - catalog_value
    not_in_catalog = lines.loc[lines["catalog_sale_price"].isna(), "line_revenue"].sum()
    line_revenue = lines["line_revenue"].sum()

    discounts = float(read_sql("""
        SELECT COALESCE(SUM(discount_amount), 0) AS d
        FROM gold.fct_sales WHERE NOT is_cancelled
    """)["d"].iloc[0])

    known_rev = lines.loc[lines["line_cost"].notna(), "line_revenue"].sum()
    known_cost = lines["line_cost"].sum()

    steps = [
        (1, "catalog_value",            "Catalog value (linked lines)",       "قيمة الكتالوج",            catalog_value,              "total"),
        (2, "price_adjustments",        "Price changes vs catalog",            "فرق السعر عن الكتالوج",    price_adjust,               "delta"),
        (3, "lines_without_catalog",    "Lines without a catalog price",       "بنود بدون سعر كتالوج",     not_in_catalog,             "delta"),
        (4, "line_revenue",             "Line revenue",                        "إيرادات البنود",           line_revenue,               "total"),
        (5, "invoice_discounts",        "Invoice discounts",                   "خصومات الفواتير",          -discounts,                 "delta"),
        (6, "net_revenue",              "Net revenue",                         "صافي الإيرادات",           line_revenue - discounts,   "total"),
        (7, "revenue_with_known_cost",  "Revenue of lines with known cost",    "إيرادات معروفة التكلفة",   known_rev,                  "info"),
        (8, "known_cost",               "Known cost",                          "التكلفة المعروفة",         -known_cost,                "info"),
        (9, "gross_profit_known",       "Gross profit (known cost lines)",     "مجمل الربح",               known_rev - known_cost,     "info"),
    ]
    return pd.DataFrame(steps, columns=["step", "key", "label", "label_ar", "amount", "kind"])


# ---------------------------------------------------------------------
# 5. Bundles
# ---------------------------------------------------------------------

def bundles(lines, products):
    linked = lines[lines["product_id"].notna()][["invoice_id", "product_id"]].drop_duplicates()
    baskets = linked.groupby("invoice_id")["product_id"].apply(lambda s: sorted(set(int(x) for x in s)))
    n_invoices = linked["invoice_id"].nunique()
    item_count = linked.groupby("product_id")["invoice_id"].nunique()

    pair_count = {}
    for basket in baskets:
        for a, b in combinations(basket, 2):
            pair_count[(a, b)] = pair_count.get((a, b), 0) + 1

    rows = []
    for (a, b), n in pair_count.items():
        if n < MIN_PAIR_COUNT:
            continue
        support = n / n_invoices
        lift = support / ((item_count[a] / n_invoices) * (item_count[b] / n_invoices))
        rows.append({"product_a": a, "product_b": b, "invoices_together": n,
                     "support_pct": 100 * support, "lift": lift})

    pairs = pd.DataFrame(rows, columns=["product_a", "product_b", "invoices_together", "support_pct", "lift"])
    if pairs.empty:
        return pairs
    names = products.set_index("product_id")["catalog_product_name"]
    pairs["product_a_name"] = pairs["product_a"].map(names)
    pairs["product_b_name"] = pairs["product_b"].map(names)
    return pairs.sort_values(["invoices_together", "lift"], ascending=False).head(TOP_PAIRS)


# ---------------------------------------------------------------------
# 6. Unlinked names (sold but missing from the catalog)
# ---------------------------------------------------------------------

def unlinked_products(lines):
    u = lines[lines["product_id"].isna()]
    return (u.groupby("written_product_name")
            .agg(lines=("invoice_item_id", "count"), units=("quantity", "sum"),
                 revenue=("line_revenue", "sum"), avg_price=("unit_sale_price", "mean"))
            .reset_index()
            .sort_values("revenue", ascending=False))


# ---------------------------------------------------------------------
# 7. Alerts
# ---------------------------------------------------------------------

def build_alerts(products, changes, unlinked):
    alerts = []

    for p in products[products["below_cost_lines"] > 0].itertuples(index=False):
        alerts.append(make_alert(
            "pricing", "high" if p.below_cost_lines >= 3 else "medium", "below_cost",
            "product", p.product_id,
            f"{p.catalog_product_name}: sold below cost on {int(p.below_cost_lines)} line(s)",
            f"{p.catalog_product_name}: اتباع بأقل من التكلفة في {int(p.below_cost_lines)} بند",
            p.below_cost_lines))

    suspicious = products[products["catalog_price_suspicious"]]
    if len(suspicious):
        alerts.append(make_alert(
            "pricing", "medium", "catalog_price_outdated", "product", None,
            f"{len(suspicious)} products have a catalog price far from their real selling price "
            f"(under half or over double) - the catalog needs updating",
            f"{len(suspicious)} منتج سعرهم في الكتالوج بعيد جداً عن سعر البيع الحقيقي - الكتالوج محتاج تحديث",
            len(suspicious)))

    discounted = products[(products["price_vs_typical"] < BELOW_TYPICAL)
                          & (products["lines"] >= MIN_LINES_FOR_ALERT)]
    for p in discounted.itertuples(index=False):
        alerts.append(make_alert(
            "pricing", "medium", "sold_below_typical_price", "product", p.product_id,
            f"{p.catalog_product_name}: sold on average at {100 * p.price_vs_typical:.0f}% of its usual price",
            f"{p.catalog_product_name}: بيتباع في المتوسط بـ {100 * p.price_vs_typical:.0f}% من سعره المعتاد",
            100 * p.price_vs_typical))

    no_reason = int((changes["reason_category"] == "no_reason_given").sum()) if len(changes) else 0
    if no_reason:
        alerts.append(make_alert(
            "pricing", "medium", "price_change_without_reason", "invoice_item", None,
            f"{no_reason} price change(s) were made without a reason",
            f"{no_reason} تعديل سعر اتعمل من غير سبب", no_reason))

    if len(unlinked):
        alerts.append(make_alert(
            "pricing", "info", "products_missing_from_catalog", "product_name", None,
            f"{len(unlinked)} sold product names are not in the catalog "
            f"({unlinked['revenue'].sum():,.0f} EGP revenue)",
            f"{len(unlinked)} منتج بيتباع ومش موجود في الكتالوج", len(unlinked)))
    return alerts

# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    lines = load_lines()
    products = product_metrics(lines)
    categories = category_metrics(products, lines)
    change_lines, change_summary = price_changes(lines)
    steps = waterfall(lines)
    pairs = bundles(lines, products)
    unlinked = unlinked_products(lines)
    alerts = build_alerts(products, change_lines, unlinked)

    write_gold(products, "pricing_product_metrics")
    write_gold(categories, "pricing_category_metrics")
    write_gold(change_summary, "pricing_price_changes")
    write_gold(steps, "pricing_waterfall")
    write_gold(pairs, "pricing_bundles")
    write_gold(unlinked, "pricing_unlinked_products")
    replace_alerts("pricing", alerts)

    # Summary (counts and shares only)
    print("=" * 60)
    print("APP 2 - PRICING & PROFITABILITY")
    print("=" * 60)
    print(f"Lines analysed            : {len(lines)}  (linked to catalog: {lines['product_id'].notna().sum()})")
    print(f"Products with sales       : {len(products)}")
    print(f"ABC classes               : {products['abc_class'].value_counts().to_dict()}")
    print(f"Product matrix            : {products['matrix_quadrant'].value_counts().to_dict()}")
    print(f"Suspicious catalog prices : {int(products['catalog_price_suspicious'].sum())}")
    print(f"Categories                : {len(categories)}")
    print(f"Price-changed lines       : {len(change_lines)}")
    print(f"Bundles (pairs >= {MIN_PAIR_COUNT})     : {len(pairs)}")
    print(f"Names missing from catalog: {len(unlinked)}")
    print(f"Alerts                    : {pd.Series([a['alert_type'] for a in alerts]).value_counts().to_dict()}")
    print("\nSaved 6 tables to schema gold + alerts")


if __name__ == "__main__":
    main()