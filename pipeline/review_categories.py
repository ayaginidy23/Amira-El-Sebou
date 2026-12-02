"""
review_categories.py
Prints the categories the AI created for each task and how many values fell
into each one. Category names are AI-generated, so this output is safe to share.
"""

import pandas as pd

from db import read_sql

pd.set_option("display.width", 140)
pd.set_option("display.max_rows", 200)

summary = read_sql("""
    SELECT t.task,
           t.category,
           t.label_ar,
           COUNT(c.raw_value)           AS distinct_values,
           COALESCE(SUM(c.occurrences), 0) AS total_rows
    FROM silver.taxonomies t
    LEFT JOIN silver.text_categories c
           ON c.task = t.task AND c.category = t.category
    GROUP BY t.task, t.category, t.label_ar
    ORDER BY t.task, total_rows DESC
""")

missing = read_sql("""
    SELECT task, COUNT(*) AS missing
    FROM silver.text_categories
    WHERE method = 'llm_missing'
    GROUP BY task
""")

print(summary.to_string(index=False))
print("\nValues the LLM could not label (llm_missing):")
print(missing.to_string(index=False) if len(missing) else "  none")