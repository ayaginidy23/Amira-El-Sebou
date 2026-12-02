"""
match_evaluation.py
Measures how accurate the AI product matching is (no AI, runs in seconds).

Ground truth = manual_product_suggestions rows that were linked to a product:
  - human  : a person reviewed the link (reviewed_by_id is set)  -> strongest truth
  - system : linked by the original system, nobody reviewed it    -> weaker truth

The AI never saw these product_ids, so comparing against them is fair.

Can run while matching is still in progress: it evaluates the names
processed so far and reports the coverage. Run again at the end for the final numbers.

Input : silver.manual_product_suggestions, silver.product_mapping, silver.products
Output: silver.match_eval_summary   (accuracy per label source and scope)
        silver.match_eval_by_method (accuracy per matching method)
        silver.match_eval_errors    (every wrong match, for review in pgAdmin)
"""

import pandas as pd

from db import read_sql, write_table


# ---------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------

def load_labels():
    """Suggestions that were linked to a catalog product = the answer key."""
    return read_sql("""
        SELECT id AS suggestion_id,
               name AS raw_name,
               product_id AS truth_id,
               CASE WHEN reviewed_by_id IS NOT NULL THEN 'human' ELSE 'system' END AS label_source
        FROM silver.manual_product_suggestions
        WHERE product_id IS NOT NULL
          AND status IN ('matched', 'approved')
          AND name IS NOT NULL
    """)


def load_mapping():
    return read_sql("""
        SELECT raw_name, product_id AS predicted_id, method, confidence
        FROM silver.product_mapping
    """)


def load_pending():
    """Suggestions the original system could NOT link (status = pending)."""
    return read_sql("""
        SELECT name AS raw_name
        FROM silver.manual_product_suggestions
        WHERE status = 'pending' AND name IS NOT NULL
    """)


# ---------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------

def metrics(df):
    """Accuracy numbers for one slice of evaluated rows."""
    n = len(df)
    if n == 0:
        return {"rows": 0, "accuracy_pct": None, "precision_pct": None, "abstain_pct": None}
    predicted = df["predicted_id"].notna()
    return {
        "rows": n,
        # correct answers out of all labeled rows
        "accuracy_pct": round(100 * df["correct"].mean(), 1),
        # when the AI DID pick a product, how often was it right
        "precision_pct": round(100 * df.loc[predicted, "correct"].mean(), 1) if predicted.any() else None,
        # how often the AI said "no match"
        "abstain_pct": round(100 * (~predicted).mean(), 1),
    }


def confidence_bucket(c):
    if pd.isna(c):
        return "none"
    if c >= 0.9:
        return "high (>=0.9)"
    if c >= 0.7:
        return "medium (0.7-0.9)"
    return "low (<0.7)"


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    labels = load_labels()
    mapping = load_mapping()
    products = read_sql("SELECT id, name FROM silver.products")
    product_name = dict(zip(products["id"], products["name"]))

    # Join answer key with AI decisions (by the written name)
    ev = labels.merge(mapping, on="raw_name", how="left")
    ev["processed"] = ev["method"].notna()
    done = ev[ev["processed"]].copy()
    done["correct"] = (done["predicted_id"].fillna(-1).astype(int)
                       == done["truth_id"].astype(int))
    done["ai_only"] = done["method"] != "exact_key"
    done["confidence_bucket"] = done["confidence"].map(confidence_bucket)

    # 1) Summary: per label source (human / system) and scope (all / AI-only)
    summary = []
    for source in ["human", "system"]:
        part = done[done["label_source"] == source]
        total_labeled = int((ev["label_source"] == source).sum())
        for scope, rows in [("all methods", part), ("AI only (not exact_key)", part[part["ai_only"]])]:
            m = metrics(rows)
            summary.append({
                "label_source": source,
                "scope": scope,
                "labeled_rows": total_labeled,
                "coverage_pct": round(100 * len(part) / total_labeled, 1) if total_labeled else None,
                **m,
            })
    summary = pd.DataFrame(summary)

    # 2) Accuracy per method and per confidence bucket (human labels only = strongest truth)
    human = done[done["label_source"] == "human"]
    by_method = pd.DataFrame([{"group": "method", "value": k, **metrics(g)}
                              for k, g in human.groupby("method")])
    by_bucket = pd.DataFrame([{"group": "confidence", "value": k, **metrics(g)}
                              for k, g in human.groupby("confidence_bucket")])
    by_method_all = pd.concat([by_method, by_bucket], ignore_index=True)

    # 3) Every wrong match, with both product names, for review in pgAdmin
    errors = done[~done["correct"]].copy()
    errors["truth_name"] = errors["truth_id"].map(product_name)
    errors["predicted_name"] = errors["predicted_id"].map(
        lambda x: product_name.get(int(x)) if pd.notna(x) else None)
    errors = errors[["label_source", "raw_name", "truth_id", "truth_name",
                     "predicted_id", "predicted_name", "method", "confidence"]]

    # 4) Pending suggestions the original system could not link: did the AI link them?
    pending = load_pending().merge(mapping, on="raw_name", how="left")
    pending_processed = int(pending["method"].notna().sum())
    pending_resolved = int(pending["predicted_id"].notna().sum())

    write_table(summary, "match_eval_summary", schema="silver")
    write_table(by_method_all, "match_eval_by_method", schema="silver")
    write_table(errors, "match_eval_errors", schema="silver")

    # Print (numbers only)
    pd.set_option("display.width", 140)
    print("=" * 70)
    print("ACCURACY SUMMARY")
    print("=" * 70)
    print(summary.to_string(index=False))
    print("\nHUMAN-LABELED ROWS BY METHOD / CONFIDENCE")
    print(by_method_all.to_string(index=False))
    print(f"\nWrong matches saved for review: {len(errors)}")
    print(f"\nPending suggestions (system could not link): {len(pending)}")
    print(f"  processed by AI so far : {pending_processed}")
    print(f"  linked to a product    : {pending_resolved}")
    print("\nSaved: silver.match_eval_summary, silver.match_eval_by_method, silver.match_eval_errors")


if __name__ == "__main__":
    main()