"""
Tools the AI assistant may use. READ-ONLY.

Shared by:
  - mcp_server.py  (exposes them to any MCP client)
  - agents.py      (the multi-agent graph calls them)

Every tool reads the gold layer only, through the read-only role
`chatbot_reader`, and returns small JSON-ready results (so they fit
in a small local model's context window).
"""
import json
import math
import os
import sys
from pathlib import Path

import pandas as pd
import sqlglot
from sqlalchemy import create_engine, text
from sqlglot import exp

ROOT = Path(__file__).resolve().parent.parent
CHAT_DB_URL = os.environ.get(
    "CHATBOT_DATABASE_URL",
    "postgresql+psycopg2://chatbot_reader:chatbot_reader_pw@localhost:4357/project4",
)
# The semantic layer reads DATABASE_URL when imported. When this file runs on its
# own (MCP server, eval) it uses the chatbot role; inside the backend it keeps app_reader.
os.environ.setdefault("DATABASE_URL", CHAT_DB_URL)
sys.path.append(str(ROOT / "semantic"))
from semantic_layer import SemanticError, list_metrics as _list_metrics, query_metric  # noqa: E402

ENGINE = create_engine(CHAT_DB_URL, pool_pre_ping=True)
MAX_ROWS = 20          # rows returned to the model
QUERY_TIMEOUT_MS = 5000


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------
def _clean(obj):
    """NaN / Infinity -> None, recursively (valid JSON)."""
    if isinstance(obj, float):
        return None if math.isnan(obj) or math.isinf(obj) else round(obj, 2)
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    return obj


def _records(df: pd.DataFrame) -> list:
    return _clean(json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False)))


def _rows(sql: str, **params) -> list:
    """Parameterized read with a time limit."""
    with ENGINE.connect() as conn:
        conn.execute(text(f"set statement_timeout = {QUERY_TIMEOUT_MS}"))
        df = pd.read_sql(text(sql), conn, params=params)
    return _records(df)


# ------------------------------------------------------------------
# Tools
# ------------------------------------------------------------------
def list_metrics() -> list:
    """The whitelisted business metrics (names and descriptions) from metrics.yaml."""
    result = _list_metrics()
    if isinstance(result, pd.DataFrame):
        result = _records(result)
    return _clean(result)


def _data_range() -> tuple[str | None, str | None]:
    """First and last day that have sales, so answers can name the period."""
    try:
        r = _rows("select min(date_day) as a, max(date_day) as b from gold.agg_daily_sales where orders > 0")[0]
        return str(r["a"])[:10], str(r["b"])[:10]
    except Exception:
        return None, None


def get_metric(metrics: list, group_by: list | None = None, start: str | None = None,
               end: str | None = None, limit: int | None = 20) -> dict:
    """
    Any whitelisted metric through the semantic layer.
    metrics: e.g. ["revenue", "orders"]; group_by: e.g. ["month"] or ["week"] or ["day"];
    start / end: "YYYY-MM-DD" (leave empty for the whole history).
    """
    if isinstance(metrics, str):
        metrics = [m.strip() for m in metrics.split(",") if m.strip()]
    if isinstance(group_by, str):
        group_by = [g.strip() for g in group_by.split(",") if g.strip()]
    kwargs = {"metrics": metrics, "group_by": group_by or []}
    if start:
        kwargs["start"] = start
    if end:
        kwargs["end"] = end
    if limit:
        kwargs["limit"] = min(int(limit), MAX_ROWS)
    try:
        result = query_metric(**kwargs)
    except SemanticError as exc:
        return {"error": str(exc)}
    if isinstance(result, pd.DataFrame):
        result = _records(result)
    first, last = _data_range()
    period = (f"{start or first} to {end or last}" if (start or end)
              else f"whole history ({first} to {last})")
    return {"metrics": metrics, "group_by": group_by or [], "period": period,
            "rows": _clean(result)[:MAX_ROWS]}


def get_kpis() -> dict:
    """This week vs last week for the main KPIs (revenue, orders, margin, collection, ...)."""
    rows = _rows("select week_ending, metric, current, previous, change_pct from gold.executive_kpis")
    return {"week_ending": rows[0]["week_ending"] if rows else None,
            "kpis": [{k: r[k] for k in ("metric", "current", "previous", "change_pct")} for r in rows]}


def get_executive_brief() -> dict:
    """The latest AI-written executive summary and its recommended actions."""
    rows = _rows("select * from gold.executive_brief limit 1")
    if not rows:
        return {"error": "no brief"}
    r = rows[0]
    keep = ("week_ending", "headline_en", "summary_en", "actions_en", "headline_ar", "summary_ar", "actions_ar")
    return {k: r[k] for k in keep if k in r}


def get_customer(customer_key: int) -> dict:
    """One customer's profile: orders, revenue, outstanding, recency, RFM, segment and its persona."""
    profile = _rows("select * from gold.customers_rfm where customer_key = :k", k=int(customer_key))
    if not profile:
        return {"error": f"customer {customer_key} not found"}
    p = profile[0]
    seg = _rows(
        "select segment, persona_ar, recommended_action_ar from gold.customers_segments where segment = :s",
        s=p.get("segment"),
    )
    return {"profile": p, "segment": seg[0] if seg else None}


def get_segments() -> list:
    """Customer segments: size, share, revenue share, average orders and recency."""
    return _rows(
        """select segment, customers, share_pct, revenue_share_pct, avg_orders, avg_revenue, avg_recency_days
           from gold.customers_segments order by customers desc"""
    )


def search_products(query: str, limit: int = 5) -> list:
    """Find products by (part of) their name, with revenue, margin and below-cost lines."""
    return _rows(
        """select catalog_product_name, product_category, revenue, units, margin_pct,
                  below_cost_lines, abc_class
           from gold.pricing_product_metrics
           where catalog_product_name ilike :q
           order by revenue desc nulls last
           limit :n""",
        q=f"%{query}%", n=min(int(limit), MAX_ROWS),
    )


def get_top_products(by: str = "revenue", limit: int = 5) -> list:
    """Top products by 'revenue', 'units', 'gross_profit' or lowest 'margin_pct'."""
    order = {
        "revenue": "revenue desc nulls last",
        "units": "units desc nulls last",
        "gross_profit": "gross_profit desc nulls last",
        "margin_pct": "margin_pct asc nulls last",
    }.get(by, "revenue desc nulls last")
    return _rows(
        f"""select catalog_product_name, product_category, revenue, units, gross_profit, margin_pct
            from gold.pricing_product_metrics order by {order} limit :n""",
        n=min(int(limit), MAX_ROWS),
    )


def get_forecast() -> dict:
    """Next-7-days forecast per series, winning model and error, plus unusual days."""
    return {
        "forecast": _rows("select * from gold.forecast_kpis"),
        "anomaly_days": _rows(
            "select date_day, revenue, expected_revenue, robust_z, direction from gold.anomaly_days"
        ),
    }


def get_treasury_status() -> dict:
    """Receivables, reconciliation, aging buckets and business-rule violations."""
    return {
        "kpis": _rows("select * from gold.treasury_kpis"),
        "aging": _rows("select bucket, invoices, outstanding, share_pct from gold.treasury_aging"),
        "violations": _rows(
            "select rule, setting, affected, detail from gold.treasury_compliance where status = 'violation'"
        ),
    }


def get_alerts(source: str | None = None, limit: int = 10) -> list:
    """Latest alerts (high severity first). source: pricing / treasury / customers / forecasting."""
    where = "where source = :source" if source else ""
    return _rows(
        f"""select source, severity, title, metric_value from gold.alerts {where}
            order by case severity when 'high' then 0 when 'medium' then 1 else 2 end, created_at desc
            limit :n""",
        source=source, n=min(int(limit), MAX_ROWS),
    )


# ------------------------------------------------------------------
# Guarded Text-to-SQL
# ------------------------------------------------------------------
WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter,
               exp.Command, exp.Merge, exp.TruncateTable)
BLOCKED_FUNCTIONS = {"pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "dblink",
                     "lo_import", "lo_export", "pg_terminate_backend", "set_config", "current_setting"}


def validate_sql(sql: str) -> str:
    """
    Accept ONE read-only SELECT over gold.* tables only. Returns safe SQL with a row limit.
    Raises ValueError with the reason otherwise. (The database role is read-only as well.)
    """
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as exc:
        raise ValueError(f"not valid SQL: {exc}") from None
    if len(statements) != 1:
        raise ValueError("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union)):
        raise ValueError("only SELECT queries are allowed")
    if any(True for _ in tree.find_all(*WRITE_NODES)):
        raise ValueError("write / DDL operations are not allowed")
    for func in tree.find_all(exp.Anonymous):
        if str(func.name).lower() in BLOCKED_FUNCTIONS:
            raise ValueError(f"function {func.name} is not allowed")
    cte_names = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not table.db and table.name in cte_names:
            continue
        if table.db != "gold":
            raise ValueError(f"table {table.sql()} is outside the gold schema")
    safe = tree.sql(dialect="postgres")
    return f"select * from ({safe}) as q limit {MAX_ROWS}"


def run_readonly_sql(sql: str) -> dict:
    """Last resort: run ONE read-only SELECT on gold.* tables (validated, max 20 rows, 5 s)."""
    try:
        safe = validate_sql(sql)
    except ValueError as exc:
        return {"error": f"rejected: {exc}"}
    try:
        return {"sql": safe, "rows": _rows(safe)}
    except Exception as exc:  # bad column names etc.
        return {"error": f"query failed: {str(exc).splitlines()[0][:200]}"}


# ------------------------------------------------------------------
# Catalog: name -> (function, one-line description with arguments)
# Used by the planner prompt and to validate tool calls.
# ------------------------------------------------------------------
TOOLS = {
    "get_metric": (get_metric, 'any metric over any period. args: {"metrics": [...], "group_by": [] or ["month"|"week"|"day"], "start": "YYYY-MM-DD" or null, "end": "YYYY-MM-DD" or null}'),
    "get_kpis": (get_kpis, "this week vs last week for the main KPIs. args: {}"),
    "get_executive_brief": (get_executive_brief, "the latest AI executive summary and actions. args: {}"),
    "get_customer": (get_customer, 'one customer profile by number. args: {"customer_key": 123}'),
    "get_segments": (get_segments, "customer segments with sizes and shares. args: {}"),
    "search_products": (search_products, 'find products by name. args: {"query": "text"}'),
    "get_top_products": (get_top_products, 'top products. args: {"by": "revenue"|"units"|"gross_profit"|"margin_pct", "limit": 5}'),
    "get_forecast": (get_forecast, "next 7 days forecast, model error and unusual days. args: {}"),
    "get_treasury_status": (get_treasury_status, "receivables, aging and rule violations. args: {}"),
    "get_alerts": (get_alerts, 'latest alerts. args: {"source": "pricing"|"treasury"|"customers"|"forecasting"|null}'),
    "list_metrics": (list_metrics, "list the available metric names. args: {}"),
    "run_readonly_sql": (run_readonly_sql, 'LAST RESORT read-only SELECT on gold.* tables. args: {"sql": "select ..."}'),
}


def call_tool(name: str, args: dict | None) -> dict:
    """Run a tool by name with validated arguments; errors come back as data, never raised."""
    if name not in TOOLS:
        return {"error": f"unknown tool {name}"}
    func = TOOLS[name][0]
    try:
        return {"result": func(**(args or {}))}
    except TypeError as exc:
        return {"error": f"bad arguments: {exc}"}
    except Exception as exc:
        return {"error": f"{exc.__class__.__name__}: {str(exc).splitlines()[0][:200]}"}
