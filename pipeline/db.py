"""
db.py
Central database connection for the whole pipeline.
Every other script imports these helpers instead of
creating its own connection.
"""

import pandas as pd
from sqlalchemy import create_engine, text

# Connection string: dialect+driver://user:password@host:port/database
DATABASE_URL = "postgresql+psycopg2://postgres:postgres@localhost:4357/project4"

# One shared engine (connection pool) for all scripts
ENGINE = create_engine(DATABASE_URL)


def read_sql(sql, **params):
    """
    Run a SELECT query and return the result as a pandas DataFrame.

    Example:
        df = read_sql("SELECT * FROM public.customers")
        df = read_sql("SELECT * FROM public.invoices WHERE id = :x", x=5)
    """
    with ENGINE.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def run_sql(sql, **params):
    """
    Run a statement that returns no rows (CREATE, DROP, INSERT, UPDATE).
    Commits on success, rolls back automatically on error.

    Example:
        run_sql("CREATE SCHEMA IF NOT EXISTS silver")
    """
    with ENGINE.begin() as conn:
        conn.execute(text(sql), params)


def write_table(df, name, schema="silver"):
    """
    Replace a table with a DataFrame.
    The old table is dropped WITH CASCADE first: dbt's staging views depend on silver
    tables, and PostgreSQL refuses a plain drop. The dbt step rebuilds those views.
    """
    with ENGINE.begin() as conn:
        conn.exec_driver_sql(f'drop table if exists "{schema}"."{name}" cascade')
    df.to_sql(name, ENGINE, schema=schema, if_exists="replace", index=False)


if __name__ == "__main__":
    # Quick self-test: runs only when you execute this file directly
    tables = read_sql("""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        ORDER BY table_name
    """)
    print(f"Connected successfully. Found {len(tables)} tables in schema 'public'.")
    print(tables["table_name"].tolist())