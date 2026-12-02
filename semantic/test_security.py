"""
test_security.py
Proves the read-only roles work: the chatbot user can read Gold (masked customers)
but cannot read raw/clean data, full customer names, or change anything.
"""

from sqlalchemy import create_engine, text

URL = "postgresql+psycopg2://{user}:{pw}@localhost:4357/project4"

CHECKS = [
    # (description, sql, should_succeed)
    ("read Gold sales",                  "SELECT count(*) FROM gold.fct_sales",            True),
    ("read masked customers",            "SELECT count(*) FROM gold.dim_customers_masked", True),
    ("read FULL customer names",         "SELECT count(*) FROM gold.dim_customers",        False),
    ("read Silver (clean data)",         "SELECT count(*) FROM silver.customers",          False),
    ("read Bronze (raw data)",           "SELECT count(*) FROM public.customers",          False),
    ("delete data",                      "DELETE FROM gold.fct_sales",                     False),
    ("drop a table",                     "DROP TABLE gold.fct_sales",                      False),
]

engine = create_engine(URL.format(user="chatbot_reader", pw="chatbot_reader_pw"))
print("Testing as user: chatbot_reader\n")

all_ok = True
for description, sql, should_succeed in CHECKS:
    try:
        with engine.begin() as conn:
            conn.execute(text(sql))
        succeeded = True
    except Exception:
        succeeded = False
    ok = succeeded == should_succeed
    all_ok &= ok
    expected = "allowed" if should_succeed else "blocked"
    print(f"  {'PASS' if ok else 'FAIL'}  {description:28} expected {expected}")

print("\nALL SECURITY CHECKS PASSED" if all_ok else "\nSOME CHECKS FAILED")