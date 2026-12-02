"""
common.py
Shared helpers for every analytics engine (Apps 1-5).

- read_sql      : run a query, numeric (Decimal) columns converted to numbers
- write_gold    : write a result table to schema gold and grant read access
- replace_alerts: each engine writes its own alerts into one shared gold.alerts table
"""

import os
from decimal import Decimal

import pandas as pd
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://postgres:postgres@localhost:4357/project4")
ENGINE = create_engine(DATABASE_URL)

READERS = ("app_reader", "chatbot_reader")

ALERT_COLUMNS = ["source", "severity", "alert_type", "entity_type", "entity_id",
                 "title", "title_ar", "metric_value", "created_at"]


def read_sql(sql, **params):
    """Run a SELECT; Decimal columns (Postgres numeric) become floats."""
    with ENGINE.connect() as conn:
        df = pd.read_sql(text(sql), conn, params=params)
    for col in df.columns:
        non_null = df[col].dropna()
        if df[col].dtype == object and len(non_null) and non_null.map(
                lambda v: isinstance(v, Decimal)).all():
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def write_gold(df, name, readers=READERS):
    """Write a result table to gold.<name> (replacing it) and grant read access."""
    df.to_sql(name, ENGINE, schema="gold", if_exists="replace", index=False)
    with ENGINE.begin() as conn:
        for role in readers:
            conn.execute(text(f'GRANT SELECT ON gold."{name}" TO {role}'))


def make_alert(source, severity, alert_type, entity_type, entity_id, title, title_ar, metric_value=None):
    """One alert row. severity: high / medium / info"""
    return {
        "source": source, "severity": severity, "alert_type": alert_type,
        "entity_type": entity_type, "entity_id": None if entity_id is None else str(entity_id),
        "title": title, "title_ar": title_ar,
        "metric_value": None if metric_value is None else float(metric_value),
        "created_at": pd.Timestamp.now(),
    }


def replace_alerts(source, alerts):
    """Replace only this engine's rows in gold.alerts, keep the other engines' rows."""
    new = pd.DataFrame(alerts, columns=ALERT_COLUMNS)
    try:
        old = read_sql("SELECT * FROM gold.alerts")
        old = old[old["source"] != source]
    except Exception:
        old = pd.DataFrame(columns=ALERT_COLUMNS)
    write_gold(pd.concat([old, new], ignore_index=True), "alerts")