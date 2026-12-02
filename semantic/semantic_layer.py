"""
semantic_layer.py
Turns a business request ("revenue by week") into safe SQL using the
definitions in metrics.yaml, and returns the result as a DataFrame.

Used by: the backend API, the chatbot, the agents and the MCP server.
Nobody writes metric SQL by hand anywhere else.

Safety:
  - metric and dimension names must exist in metrics.yaml (whitelist)
  - filter values and dates are always sent as query parameters, never pasted into SQL
"""

import os
from pathlib import Path

import pandas as pd
import yaml
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://postgres:postgres@localhost:4357/project4")
ENGINE = create_engine(DATABASE_URL)

CONFIG = yaml.safe_load((Path(__file__).parent / "metrics.yaml").read_text(encoding="utf-8"))
DATASETS = CONFIG["datasets"]
METRICS = CONFIG["metrics"]

# Every dataset automatically gets these time dimensions from its date column
TIME_GRAINS = {
    "day": "{date}",
    "week": "date_trunc('week', {date})::date",
    "month": "date_trunc('month', {date})::date",
}


class SemanticError(ValueError):
    """Raised when a request uses an unknown metric, dimension or mixes datasets."""


def dimensions_of(dataset):
    """All dimensions of a dataset: its own + day / week / month."""
    ds = DATASETS[dataset]
    dims = dict(ds.get("dimensions", {}))
    for grain, template in TIME_GRAINS.items():
        dims[grain] = template.format(date=ds["date_column"])
    return dims


def list_metrics():
    """Catalog of all metrics: used by dashboards, the chatbot and the MCP server."""
    return [
        {
            "name": name,
            "label": m["label"],
            "label_ar": m.get("label_ar"),
            "description": m["description"],
            "dataset": m["dataset"],
            "format": m.get("format", "number"),
            "dimensions": sorted(dimensions_of(m["dataset"])),
        }
        for name, m in METRICS.items()
    ]


def build_sql(metrics, group_by=None, start=None, end=None, filters=None,
              order_by=None, limit=None):
    """Validate the request and build (sql, params). Never executes anything."""
    if isinstance(metrics, str):
        metrics = [metrics]
    group_by = list(group_by or [])
    filters = dict(filters or {})

    unknown = [m for m in metrics if m not in METRICS]
    if unknown:
        raise SemanticError(f"Unknown metric(s): {unknown}. Available: {sorted(METRICS)}")

    datasets = {METRICS[m]["dataset"] for m in metrics}
    if len(datasets) > 1:
        raise SemanticError(f"Metrics come from different datasets {sorted(datasets)}; "
                            "request them separately.")
    dataset = datasets.pop()
    ds = DATASETS[dataset]
    dims = dimensions_of(dataset)

    bad = [d for d in group_by + list(filters) if d not in dims]
    if bad:
        raise SemanticError(f"Unknown dimension(s) {bad} for dataset '{dataset}'. "
                            f"Available: {sorted(dims)}")

    select = [f"{dims[d]} AS {d}" for d in group_by]
    select += [f"{METRICS[m]['sql']} AS {m}" for m in metrics]

    where, params = [], {}
    if start:
        where.append(f"{ds['date_column']} >= :start")
        params["start"] = start
    if end:
        where.append(f"{ds['date_column']} <= :end")
        params["end"] = end
    for i, (dim, value) in enumerate(filters.items()):
        key = f"f{i}"
        if isinstance(value, (list, tuple)):
            where.append(f"{dims[dim]} = ANY(:{key})")
            params[key] = list(value)
        else:
            where.append(f"{dims[dim]} = :{key}")
            params[key] = value

    sql = f"SELECT {', '.join(select)} FROM {ds['table']}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    if group_by:
        sql += " GROUP BY " + ", ".join(str(i + 1) for i in range(len(group_by)))
        sql += f" ORDER BY {order_by} DESC NULLS LAST" if order_by in metrics else " ORDER BY 1"
    if limit:
        sql += " LIMIT :limit"
        params["limit"] = int(limit)

    return sql, params


def query_metric(metrics, group_by=None, start=None, end=None, filters=None,
                 order_by=None, limit=None):
    """
    Examples:
        query_metric("revenue")
        query_metric("revenue", group_by=["week"])
        query_metric(["gross_margin_pct", "units_sold"], group_by=["product_category"],
                     order_by="units_sold", limit=5)
        query_metric("outstanding", filters={"payment_status": ["partial", "unpaid"]})
    """
    sql, params = build_sql(metrics, group_by, start, end, filters, order_by, limit)
    with ENGINE.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)