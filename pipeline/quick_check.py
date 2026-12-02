"""
quick_check.py
Runs the two progress queries for product matching and prints the results.
Read-only: safe to run while product_matching.py is running.
"""

import pandas as pd

from db import read_sql

pd.set_option("display.width", 120)

FREQUENCY_SQL = """
WITH names AS (
    SELECT product_name AS name FROM silver.invoice_items
    UNION ALL
    SELECT name FROM silver.manual_product_suggestions
),
counts AS (
    SELECT name, COUNT(*) AS n
    FROM names
    WHERE name IS NOT NULL
    GROUP BY name
)
SELECT CASE WHEN n <= 2 THEN '1 invoice line'
            WHEN n <= 4 THEN '2 invoice lines'
            ELSE '3+ invoice lines' END AS frequency,
       COUNT(*) AS names_left,
       SUM(n)   AS rows_affected
FROM counts
WHERE name NOT IN (SELECT raw_name FROM silver.product_mapping)
GROUP BY 1
ORDER BY 1
"""

METHODS_SQL = """
SELECT method,
       COUNT(*) AS names,
       COUNT(product_id) AS matched,
       ROUND(AVG(confidence)::numeric, 2) AS avg_confidence
FROM silver.product_mapping
GROUP BY method
ORDER BY names DESC
"""

print("1) Names still waiting for AI, by how often they appear:")
print(read_sql(FREQUENCY_SQL).to_string(index=False))

print("\n2) Matching results so far:")
print(read_sql(METHODS_SQL).to_string(index=False))