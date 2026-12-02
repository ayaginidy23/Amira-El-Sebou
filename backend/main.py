"""
Project 4 - read-only API for the React frontend.

Connects as the read-only role `app_reader`, which can only SELECT from the
gold schema. One endpoint per page, GET only.

Run:   uvicorn main:app --reload --port 8000
Docs:  http://localhost:8000/docs
"""
import json
import math
import os
import sys
import traceback
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text

# ------------------------------------------------------------------
# Database: the read-only role. Must be set BEFORE importing the
# semantic layer, because it reads DATABASE_URL when it is imported.
# ------------------------------------------------------------------
DATABASE_URL = "postgresql+psycopg2://app_reader:app_reader_pw@localhost:4357/project4"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)

SEMANTIC_DIR = Path(__file__).resolve().parent.parent / "semantic"
AI_DIR = Path(__file__).resolve().parent.parent / "ai"
sys.path.append(str(SEMANTIC_DIR))
sys.path.append(str(AI_DIR))
from semantic_layer import SemanticError, list_metrics, query_metric  # noqa: E402

import auth  # noqa: E402
from auth import require  # noqa: E402

VIEWER, MANAGER, ADMIN = require("viewer"), require("manager"), require("admin")

ENGINE = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)

app = FastAPI(title="Project 4 Analytics API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def show_error(request: Request, exc: Exception):
    """Development helper: return the real error instead of a bare 'Internal Server Error'."""
    return JSONResponse(
        status_code=500,
        content={
            "error": type(exc).__name__,
            "detail": str(exc)[:600],
            "trace": traceback.format_exc().splitlines()[-8:],
        },
    )


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------
def clean(obj):
    """Recursively replace NaN / Infinity (not valid JSON) with None -> null."""
    if isinstance(obj, float):
        return None if math.isnan(obj) or math.isinf(obj) else obj
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [clean(v) for v in obj]
    return obj


def to_records(df: pd.DataFrame) -> list:
    """DataFrame -> list of dicts. to_json handles Decimal, dates and NaN -> null."""
    return json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False))


def rows(sql: str, **params) -> list:
    """Run a parameterized SELECT and return JSON-ready rows."""
    with ENGINE.connect() as conn:
        df = pd.read_sql(text(sql), conn, params=params)
    return to_records(df)


def table(name: str, order: str | None = None, limit: int | None = None) -> list:
    """SELECT * from a gold table. `name` and `order` are fixed in this file, never user input."""
    sql = f"select * from gold.{name}"
    if order:
        sql += f" order by {order}"
    if limit:
        sql += f" limit {int(limit)}"
    return rows(sql)


def parse_json(value, default):
    """Columns stored as JSON text -> Python objects (NaN is cleaned later)."""
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def alerts(source: str | None = None, limit: int = 50) -> list:
    """Alerts sorted by severity (high first), then newest."""
    where = "where source = :source" if source else ""
    return rows(
        f"""
        select * from gold.alerts
        {where}
        order by case severity when 'high' then 0 when 'medium' then 1 else 2 end,
                 created_at desc
        limit :limit
        """,
        source=source,
        limit=limit,
    )


# ------------------------------------------------------------------
# General
# ------------------------------------------------------------------
@app.get("/api/health")
def health():
    rows("select 1 as ok")
    return {"status": "ok"}


# ------------------------------------------------------------------
# Login
# ------------------------------------------------------------------
class LoginRequest(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(req: LoginRequest):
    """Username + password -> signed token (8 hours) + the user's role."""
    return auth.login(req.username, req.password)


@app.get("/api/me")
def me(user: dict = Depends(auth.current_user)):
    return user


@app.get("/api/metrics")
def metrics(user: dict = Depends(VIEWER)):
    """The whitelist of metrics in semantic/metrics.yaml."""
    return clean(list_metrics())


@app.get("/api/metric")
def metric(
    metrics: str = Query(..., description="comma separated, e.g. revenue,orders"),
    group_by: str | None = Query(None, description="comma separated, e.g. day"),
    start: str | None = None,
    end: str | None = None,
    limit: int | None = None,
    user: dict = Depends(VIEWER),
):
    """Any whitelisted metric through the semantic layer (safe, parameterized SQL)."""
    try:
        result = query_metric(
            metrics=[m.strip() for m in metrics.split(",") if m.strip()],
            group_by=[g.strip() for g in group_by.split(",") if g.strip()] if group_by else None,
            start=start,
            end=end,
            limit=limit,
        )
    except SemanticError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if isinstance(result, pd.DataFrame):
        result = to_records(result)
    return clean(result)


# ------------------------------------------------------------------
# App 1 - Executive overview
# ------------------------------------------------------------------
@app.get("/api/executive")
def executive(user: dict = Depends(VIEWER)):
    brief_rows = table("executive_brief", limit=1)
    brief = brief_rows[0] if brief_rows else {}
    # JSON text columns -> real lists / dicts (any *_en columns pass through as they are)
    brief["actions"] = parse_json(brief.pop("actions_ar", None), [])
    if "actions_en" in brief:
        brief["actions_en"] = parse_json(brief["actions_en"], [])
    brief["facts"] = parse_json(brief.pop("facts_json", None), {})

    daily = table("agg_daily_sales")
    date_cols = [c for c in (daily[0].keys() if daily else []) if "date" in c or c == "day"]
    if date_cols:
        daily.sort(key=lambda r: r.get(date_cols[0]) or "")

    return clean({
        "kpis": table("executive_kpis"),
        "brief": brief,
        "root_cause": table("executive_root_cause"),
        "alerts_summary": table("executive_alerts_summary"),
        "alerts": alerts(limit=20),
        "data_quality": table("executive_data_quality"),
        "daily": daily,
    })


@app.get("/api/overview_kpis")
def overview_kpis(days: int | None = Query(None, ge=1, le=366), user: dict = Depends(VIEWER)):
    """
    The overview KPI tiles for any period, through the semantic layer.
    days=7  -> last 7 days vs the 7 days before
    days=28 -> last 28 days vs the 28 days before
    no days -> the whole history (no comparison)
    """
    last_day = _last_sales_day()
    if days:
        cur_first = last_day - timedelta(days=days - 1)
        prev_last = cur_first - timedelta(days=1)
        prev_first = prev_last - timedelta(days=days - 1)
        current = _tile_values(cur_first, last_day)
        previous = _tile_values(prev_first, prev_last)
    else:
        cur_first, prev_first, prev_last = None, None, None
        current, previous = _tile_values(None, None), {}

    kpis = {}
    for name, value in current.items():
        before = previous.get(name)
        change = None
        if value is not None and before not in (None, 0):
            change = (value - before) / abs(before) * 100
        kpis[name] = {"current": value, "previous": before, "change_pct": change}

    return clean({
        "period": {
            "days": days,
            "start": str(cur_first) if cur_first else None,
            "end": str(last_day),
            "previous_start": str(prev_first) if prev_first else None,
            "previous_end": str(prev_last) if prev_last else None,
        },
        "kpis": kpis,
    })


_END_INCLUSIVE = None  # does the semantic layer include the `end` date? detected once


def _last_sales_day() -> date:
    value = rows("select max(date_day) as d from gold.agg_daily_sales where orders > 0")[0]["d"]
    return date.fromisoformat(str(value)[:10])


def _first_row(result) -> dict:
    if isinstance(result, pd.DataFrame):
        result = to_records(result)
    return result[0] if result else {}


def _semantic(metrics: list, first: date | None, last: date | None) -> dict:
    """One semantic-layer call for a date range [first, last] (both days included)."""
    global _END_INCLUSIVE
    kwargs = {}
    if first and last:
        if _END_INCLUSIVE is None:
            # Ask for a single day with start == end: rows come back only if `end` is inclusive
            probe = _first_row(query_metric(metrics=["orders"], group_by=[],
                                            start=str(last), end=str(last)))
            _END_INCLUSIVE = bool(probe.get("orders"))
        end = last if _END_INCLUSIVE else last + timedelta(days=1)
        kwargs = {"start": str(first), "end": str(end)}
    return _first_row(query_metric(metrics=metrics, group_by=[], **kwargs))


def _tile_values(first: date | None, last: date | None) -> dict:
    """The five period-dependent tiles. One call per semantic dataset."""
    sales = _semantic(["revenue", "collection_rate_pct", "active_customers",
                       "cancellation_rate_pct"], first, last)
    items = _semantic(["gross_margin_pct"], first, last)
    cash = _semantic(["expenses"], first, last)

    revenue = sales.get("revenue")
    margin = items.get("gross_margin_pct")
    expenses = cash.get("expenses") or 0
    profit = revenue * margin / 100 - expenses if revenue is not None and margin is not None else None
    return {
        "revenue": revenue,
        "net_profit_estimate": profit,
        "collection_rate_pct": sales.get("collection_rate_pct"),
        "active_customers": sales.get("active_customers"),
        "cancellation_rate_pct": sales.get("cancellation_rate_pct"),
    }


# ------------------------------------------------------------------
# App 2 - Pricing & profitability
# ------------------------------------------------------------------
@app.get("/api/pricing")
def pricing(user: dict = Depends(VIEWER)):
    return clean({
        "products": table("pricing_product_metrics", order="revenue desc nulls last"),
        "categories": table("pricing_category_metrics", order="revenue desc nulls last"),
        "waterfall": table("pricing_waterfall", order="step"),
        "bundles": table("pricing_bundles", order="lift desc", limit=30),
        "unlinked": table("pricing_unlinked_products", order="revenue desc nulls last", limit=50),
        "price_changes": table("pricing_price_changes", limit=100),
        "alerts": alerts("pricing"),
    })


# ------------------------------------------------------------------
# App 3 - Customers & retention
# ------------------------------------------------------------------
@app.get("/api/customers")
def customers(user: dict = Depends(MANAGER)):
    return clean({
        "kpis": table("customers_kpis"),
        "segments": table("customers_segments", order="customers desc"),
        "cohorts": table("customers_cohorts", order="cohort_week, week_offset"),
        "repeat_by_category": table("customers_repeat_by_category", order="customers desc"),
        "top_customers": table("customers_rfm", order="revenue desc nulls last", limit=100),
    })


_CUSTOMER_FILTER = None


def _invoice_customer_filter() -> str:
    """
    customer_key on the customers pages is the MERGED (golden) customer id, while invoices keep
    the original customer_id. Pick the right link once, from the columns that actually exist:
    a key on the invoices themselves if there is one, else every original id merged into the key.
    """
    global _CUSTOMER_FILTER
    if _CUSTOMER_FILTER is None:
        def columns(table):
            return {r["column_name"] for r in rows(
                "select column_name from information_schema.columns where table_schema = 'gold' and table_name = :t",
                t=table)}
        sales, dim = columns("fct_sales"), columns("dim_customers")
        if "customer_key" in sales:
            _CUSTOMER_FILTER = "customer_key = :k"
        elif "golden_customer_id" in sales:
            _CUSTOMER_FILTER = "golden_customer_id = :k"
        elif {"golden_customer_id", "customer_id"} <= dim:
            _CUSTOMER_FILTER = ("(customer_id = :k or customer_id in "
                                "(select customer_id from gold.dim_customers where golden_customer_id = :k))")
        else:
            _CUSTOMER_FILTER = "customer_id = :k"
    return _CUSTOMER_FILTER


@app.get("/api/customers/{customer_key}")
def customer_detail(customer_key: int, user: dict = Depends(MANAGER)):
    """Customer 360: profile + segment + invoices + open balance."""
    profile = rows("select * from gold.customers_rfm where customer_key = :k", k=customer_key)
    if not profile:
        raise HTTPException(status_code=404, detail="customer not found")
    segment = profile[0].get("segment")
    return clean({
        "profile": profile[0],
        "segment": rows("select * from gold.customers_segments where segment = :s", s=segment),
        "invoices": rows(
            f"select * from gold.fct_sales where {_invoice_customer_filter()} order by invoice_date desc limit 50",
            k=customer_key,
        ),
        "debt": rows("select * from gold.treasury_top_debtors where customer_key = :k", k=customer_key),
    })


# ------------------------------------------------------------------
# App 4 - Treasury & reconciliation
# ------------------------------------------------------------------
@app.get("/api/treasury")
def treasury(user: dict = Depends(VIEWER)):
    # Invoice status table, read once; explanation_en is included when translate_columns.py has run
    with ENGINE.connect() as conn:
        status = pd.read_sql(text("select * from gold.treasury_invoice_status"), conn)
    text_cols = [c for c in ("explanation_ar", "explanation_en") if c in status.columns]
    status_counts = (
        status.groupby("reconciliation_status")
        .agg(invoices=("reconciliation_status", "size"), **{c: (c, "first") for c in text_cols})
        .reset_index()
        .sort_values("invoices", ascending=False)
    )
    open_cols = ["invoice_id", "invoice_number", "invoice_date", "reconciliation_status", *text_cols,
                 "total_amount", "paid_amount", "remaining_amount", "days_outstanding"]
    open_invoices = (
        status[status["remaining_amount"] > 0][open_cols]
        .sort_values("days_outstanding", ascending=False, na_position="last")
        .head(100)
    )

    return clean({
        "kpis": table("treasury_kpis"),
        "status_counts": to_records(status_counts),
        "open_invoices": to_records(open_invoices),
        "daily_cash": table("treasury_daily_cash", order="movement_date"),
        "aging": table("treasury_aging"),
        "top_debtors": table("treasury_top_debtors", order="outstanding desc", limit=20),
        "compliance": table("treasury_compliance"),
        "method_mix": table("treasury_method_mix", order="amount desc"),
        "anomalies": table("treasury_anomalies"),
        "alerts": alerts("treasury"),
    })


# ------------------------------------------------------------------
# App 5 - Forecasting & anomalies
# ------------------------------------------------------------------
@app.get("/api/forecast")
def forecast(user: dict = Depends(VIEWER)):
    return clean({
        "kpis": table("forecast_kpis"),
        "backtest": table("forecast_backtest", order="series, wape_pct"),
        "daily": table("forecast_daily", order="series, date"),
        "anomaly_days": table("anomaly_days", order="date_day desc"),
        "anomaly_invoices": table("anomaly_invoices", order="max_abs_z desc", limit=50),
        "anomaly_expenses": table("anomaly_expenses", order="robust_z desc"),
    })


# ------------------------------------------------------------------
# Final app - AI assistant (multi-agent over the read-only tools)
# ------------------------------------------------------------------
class ChatRequest(BaseModel):
    question: str
    lang: str = "en"


@app.post("/api/chat")
def chat(req: ChatRequest, user: dict = Depends(MANAGER)):
    """Cache, or Planner -> Data -> Analyst -> Critic -> Reporter (see ai/agents.py). Saved to app.chat_log."""
    question = req.question.strip()
    if not question or len(question) > 500:
        raise HTTPException(status_code=400, detail="question must be 1-500 characters")
    from agents import answer  # imported on first use, so the dashboards start fast
    return clean(answer(question, "ar" if req.lang == "ar" else "en", username=user["username"]))


class FeedbackRequest(BaseModel):
    value: int  # 1 = helpful, -1 = not helpful


@app.post("/api/chat/{chat_id}/feedback")
def chat_feedback(chat_id: int, req: FeedbackRequest, user: dict = Depends(MANAGER)):
    import memory
    if not memory.set_feedback(chat_id, req.value):
        raise HTTPException(status_code=404, detail="chat not found")
    return {"ok": True}


@app.get("/api/chat/history")
def chat_history(limit: int = Query(30, ge=1, le=100), user: dict = Depends(MANAGER)):
    """The logged-in user's own past questions and answers (never other users')."""
    import memory
    return clean({"items": to_records(pd.DataFrame(memory.history(user["username"], limit)))})


@app.get("/api/chat/log")
def chat_log(user: dict = Depends(ADMIN)):
    """Admin only: recent questions and assistant statistics."""
    import memory
    return clean({"stats": memory.stats(), "recent": to_records(pd.DataFrame(memory.recent(100)))})


@app.on_event("startup")
def warm_up_assistant():
    """Load the chat model in the background so the first question does not wait for it."""
    if os.environ.get("CHAT_WARMUP", "1") == "0":
        return
    import threading

    def run():
        try:
            from agents import warm_up
            warm_up()
        except Exception as exc:  # the dashboards must start even if the AI part is not ready
            print(f"[startup] assistant warm-up skipped: {exc}")

    threading.Thread(target=run, daemon=True).start()