"""
forecasting.py
App 5 engine: Forecasting & Anomaly detection.
Only numpy and pandas are used: every model is written here and easy to explain.

Series: daily revenue and daily orders (gold.agg_daily_sales, days with no sales = 0).

1. Model tournament (6 models):
   naive, seasonal_naive (same weekday last week), moving_average_7,
   weekday_mean (average of the same weekday, last 4 weeks),
   dow_regression (trend + day-of-week effects, least squares),
   holt_winters (level + weekly season, exponential smoothing)
2. Backtesting: rolling origin over the last days, horizon 14. Score = WAPE.
   The model with the lowest WAPE wins; it must beat seasonal_naive to be trusted.
3. Conformal prediction intervals (80%): built from the winner's real backtest errors,
   one width per forecast step, so the range is honest about uncertainty.
4. Anomalies:
   - days: robust z-score of residuals from the dow_regression fit
   - invoices: robust z-score of amount, discount %, items and units
   - expenses: robust z-score of the amount within its category
   - LLM (optional): one-sentence Arabic explanation per anomalous day,
     written ONLY from aggregated facts of that day
5. Alerts for App 1.

Output tables (schema gold): forecast_backtest, forecast_daily, forecast_kpis,
anomaly_days, anomaly_invoices, anomaly_expenses, and rows in gold.alerts (source = 'forecasting').
"""

import numpy as np
import ollama
import pandas as pd
from pydantic import BaseModel

from common import make_alert, read_sql, replace_alerts, write_gold

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

HORIZON = 14              # days to forecast
N_ORIGINS = 8             # backtest folds (rolling origin)
ALPHA = 0.20              # 1 - ALPHA = 80% prediction interval
Z_DAY = 3.0               # robust z above this -> anomalous day
Z_TXN = 4.0               # robust z above this -> anomalous invoice / expense
USE_LLM = True            # explain anomalous days in Arabic
LLM_MODEL = "qwen3.5:4b"
MAX_EXPLAINED_DAYS = 6
SERIES = ["revenue", "orders"]


# ---------------------------------------------------------------------
# Models: each takes (train values, train weekdays, future weekdays, h) -> h forecasts
# ---------------------------------------------------------------------

def m_naive(y, dow_tr, dow_fu, h):
    return np.repeat(y[-1], h)


def m_seasonal_naive(y, dow_tr, dow_fu, h):
    return np.array([y[len(y) - 7 + (i % 7)] for i in range(h)])


def m_moving_average_7(y, dow_tr, dow_fu, h):
    return np.repeat(y[-7:].mean(), h)


def m_weekday_mean(y, dow_tr, dow_fu, h):
    recent_y, recent_dow = y[-28:], dow_tr[-28:]
    overall = recent_y.mean()
    return np.array([recent_y[recent_dow == d].mean() if (recent_dow == d).any() else overall
                     for d in dow_fu])


def _dow_design(t, dow):
    """Columns: intercept, trend, 6 weekday dummies (Monday is the baseline)."""
    X = np.column_stack([np.ones(len(t)), t])
    dummies = np.column_stack([(dow == d).astype(float) for d in range(2, 8)])
    return np.column_stack([X, dummies])


def m_dow_regression(y, dow_tr, dow_fu, h):
    t_tr = np.arange(len(y))
    t_fu = np.arange(len(y), len(y) + h)
    coef, *_ = np.linalg.lstsq(_dow_design(t_tr, dow_tr), y, rcond=None)
    return _dow_design(t_fu, dow_fu) @ coef


def _holt_winters_fit(y, alpha, gamma, period=7):
    level = y[:period].mean()
    season = y[:period] - level
    sse = 0.0
    for t in range(period, len(y)):
        s = season[t % period]
        sse += (y[t] - (level + s)) ** 2
        new_level = alpha * (y[t] - s) + (1 - alpha) * level
        season[t % period] = gamma * (y[t] - new_level) + (1 - gamma) * s
        level = new_level
    return level, season, sse


def m_holt_winters(y, dow_tr, dow_fu, h, period=7):
    best = None
    for alpha in (0.1, 0.3, 0.5):
        for gamma in (0.1, 0.3, 0.5):
            level, season, sse = _holt_winters_fit(y.astype(float).copy(), alpha, gamma, period)
            if best is None or sse < best[2]:
                best = (level, season.copy(), sse)
    level, season, _ = best
    return np.array([level + season[(len(y) + i) % period] for i in range(h)])


MODELS = {
    "naive": m_naive,
    "seasonal_naive": m_seasonal_naive,
    "moving_average_7": m_moving_average_7,
    "weekday_mean": m_weekday_mean,
    "dow_regression": m_dow_regression,
    "holt_winters": m_holt_winters,
}


# ---------------------------------------------------------------------
# Backtest, winner, conformal intervals
# ---------------------------------------------------------------------

def backtest(y, dow, dates):
    rows = []
    first_origin = len(y) - HORIZON - N_ORIGINS + 1
    for origin in range(first_origin, len(y) - HORIZON + 1):
        actual = y[origin:origin + HORIZON]
        for name, model in MODELS.items():
            pred = np.maximum(model(y[:origin], dow[:origin], dow[origin:origin + HORIZON], HORIZON), 0)
            for step in range(HORIZON):
                rows.append({"model": name, "origin": dates[origin], "step": step + 1,
                             "actual": actual[step], "forecast": pred[step],
                             "abs_error": abs(actual[step] - pred[step])})
    return pd.DataFrame(rows)


def score(bt):
    s = (bt.groupby("model")
         .agg(mae=("abs_error", "mean"), total_abs_error=("abs_error", "sum"), total_actual=("actual", "sum"))
         .reset_index())
    s["wape_pct"] = 100 * s["total_abs_error"] / s["total_actual"].clip(lower=1e-9)
    baseline = s.loc[s["model"] == "seasonal_naive", "wape_pct"].iloc[0]
    s["improvement_vs_baseline_pct"] = 100 * (baseline - s["wape_pct"]) / baseline
    return s.drop(columns=["total_abs_error", "total_actual"]).sort_values("wape_pct")


def conformal_widths(bt, model):
    """One interval half-width per forecast step, from real backtest errors."""
    errs = bt[bt["model"] == model]
    widths = {}
    for step, g in errs.groupby("step"):
        n = len(g)
        level = min(1.0, np.ceil((n + 1) * (1 - ALPHA)) / n)
        widths[step] = np.quantile(g["abs_error"], level)
    return widths


# ---------------------------------------------------------------------
# Anomalies
# ---------------------------------------------------------------------

def robust_z(x):
    """Distance from the median in robust standard deviations (not fooled by outliers)."""
    x = np.asarray(x, dtype=float)
    med = np.nanmedian(x)
    mad = np.nanmedian(np.abs(x - med))
    scale = 1.4826 * mad if mad > 0 else np.nanstd(x)
    return np.zeros_like(x) if not scale else (x - med) / scale


def anomaly_days(daily, y, dow):
    t = np.arange(len(y))
    coef, *_ = np.linalg.lstsq(_dow_design(t, dow), y, rcond=None)
    expected = np.maximum(_dow_design(t, dow) @ coef, 0)
    z = robust_z(y - expected)
    out = daily[["date_day", "day_name", "orders", "revenue", "discounts", "cancelled_orders"]].copy()
    out["expected_revenue"] = expected
    out["robust_z"] = z
    out["direction"] = np.where(z > 0, "spike", "drop")
    return out[np.abs(z) > Z_DAY].sort_values("robust_z", key=np.abs, ascending=False)


def anomaly_invoices(invoices):
    inv = invoices.copy()
    inv["discount_pct"] = np.where(inv["subtotal"] > 0, 100 * inv["discount_amount"] / inv["subtotal"], 0)
    features = {"total_amount": np.log1p(inv["total_amount"].clip(lower=0)),
                "discount_pct": inv["discount_pct"],
                "items_count": inv["items_count"],
                "units": np.log1p(inv["units"].clip(lower=0))}
    zs = pd.DataFrame({f"z_{k}": robust_z(v) for k, v in features.items()}, index=inv.index)
    inv = pd.concat([inv, zs], axis=1)
    inv["max_abs_z"] = zs.abs().max(axis=1)
    inv["reasons"] = zs.apply(lambda r: ",".join(k[2:] for k, v in r.items() if abs(v) > Z_TXN), axis=1)
    return inv[inv["max_abs_z"] > Z_TXN].sort_values("max_abs_z", ascending=False)


def anomaly_expenses(expenses):
    e = expenses.copy()
    e["robust_z"] = e.groupby("expense_category")["expense_amount"].transform(
        lambda s: pd.Series(robust_z(np.log1p(s)), index=s.index) if len(s) >= 5 else 0.0)
    return e[e["robust_z"].abs() > Z_TXN].sort_values("robust_z", key=np.abs, ascending=False)


# ---------------------------------------------------------------------
# LLM explanations (aggregated facts only)
# ---------------------------------------------------------------------

class Explanation(BaseModel):
    explanation_ar: str


EXPLAIN_PROMPT = """You are a retail analyst. One day's sales were unusual. Facts (all the facts you have):
- Date: {date} ({day_name})
- Revenue: {revenue:,.0f} EGP, expected about {expected:,.0f} EGP ({direction})
- Orders: {orders}, cancelled orders: {cancelled}
- Discounts given: {discounts:,.0f} EGP
- Largest invoice that day: {largest:,.0f} EGP ({largest_share:.0f}% of the day's revenue)

Write ONE short sentence in Arabic with the most likely explanation, using ONLY these facts.
If the facts do not explain it, say the cause is not clear from the data.
Answer with JSON only."""


def explain_days(days, invoices):
    if not USE_LLM or days.empty:
        days["explanation_ar"] = None
        return days
    explanations = []
    for d in days.head(MAX_EXPLAINED_DAYS).itertuples(index=False):
        that_day = invoices[invoices["invoice_date"] == d.date_day]
        largest = that_day["total_amount"].max() if len(that_day) else 0.0
        prompt = EXPLAIN_PROMPT.format(
            date=d.date_day, day_name=d.day_name, revenue=d.revenue, expected=d.expected_revenue,
            direction="higher than usual" if d.direction == "spike" else "lower than usual",
            orders=d.orders, cancelled=d.cancelled_orders, discounts=d.discounts,
            largest=largest, largest_share=100 * largest / d.revenue if d.revenue else 0)
        try:
            r = ollama.chat(model=LLM_MODEL, messages=[{"role": "user", "content": prompt}],
                            format=Explanation.model_json_schema(),
                            options={"temperature": 0, "num_ctx": 2048, "num_predict": 150}, think=False)
            explanations.append(Explanation.model_validate_json(r["message"]["content"]).explanation_ar)
            print(f"  explained anomaly on {d.date_day}")
        except Exception as error:
            print(f"  explanation FAILED for {d.date_day}: {str(error)[:80]}")
            explanations.append(None)
    days["explanation_ar"] = explanations + [None] * (len(days) - len(explanations))
    return days


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    daily = read_sql("SELECT * FROM gold.agg_daily_sales ORDER BY date_day")
    daily["date_day"] = pd.to_datetime(daily["date_day"]).dt.date
    invoices = read_sql("""
        SELECT invoice_id, invoice_date, total_amount, subtotal, discount_amount, items_count, units
        FROM gold.fct_sales WHERE NOT is_cancelled
    """)
    invoices["invoice_date"] = pd.to_datetime(invoices["invoice_date"]).dt.date
    expenses = read_sql("""
        SELECT expense_id, expense_date, expense_amount, expense_category
        FROM staging.stg_expenses
    """)

    dates = daily["date_day"].tolist()
    dow = daily["day_of_week"].to_numpy()
    last = pd.Timestamp(dates[-1])
    future_dates = [(last + pd.Timedelta(days=i + 1)).date() for i in range(HORIZON)]
    future_dow = np.array([pd.Timestamp(d).isoweekday() for d in future_dates])

    all_scores, forecast_rows, kpi_rows = [], [], []
    for series in SERIES:
        y = daily[series].to_numpy(dtype=float)
        bt = backtest(y, dow, dates)
        scores = score(bt).assign(series=series)
        winner = scores.iloc[0]["model"]
        widths = conformal_widths(bt, winner)
        pred = np.maximum(MODELS[winner](y, dow, future_dow, HORIZON), 0)
        all_scores.append(scores)

        for d, v in zip(dates, y):
            forecast_rows.append({"series": series, "date": d, "kind": "actual", "value": v,
                                  "lower": None, "upper": None, "model": None})
        for i, (d, v) in enumerate(zip(future_dates, pred)):
            w = widths[i + 1]
            forecast_rows.append({"series": series, "date": d, "kind": "forecast", "value": v,
                                  "lower": max(v - w, 0), "upper": v + w, "model": winner})

        win = scores.iloc[0]
        kpi_rows.append({
            "series": series, "winner_model": winner, "wape_pct": win["wape_pct"],
            "improvement_vs_baseline_pct": win["improvement_vs_baseline_pct"],
            "last_7_days": y[-7:].sum(), "next_7_days_forecast": pred[:7].sum(),
            "next_7_days_change_pct": 100 * (pred[:7].sum() - y[-7:].sum()) / max(y[-7:].sum(), 1e-9),
            "interval_level_pct": 100 * (1 - ALPHA)})

    scores_df = pd.concat(all_scores, ignore_index=True)
    forecast_df = pd.DataFrame(forecast_rows)
    kpis = pd.DataFrame(kpi_rows)

    days = anomaly_days(daily, daily["revenue"].to_numpy(dtype=float), dow)
    print("Explaining anomalous days..." if USE_LLM and len(days) else "No LLM explanations needed")
    days = explain_days(days, invoices)
    inv_anom = anomaly_invoices(invoices)
    exp_anom = anomaly_expenses(expenses)

    alerts = []
    rev = kpis[kpis["series"] == "revenue"].iloc[0]
    if rev["next_7_days_change_pct"] < -20:
        alerts.append(make_alert(
            "forecasting", "medium", "revenue_drop_expected", "series", "revenue",
            f"Next 7 days revenue is forecast {abs(rev['next_7_days_change_pct']):.0f}% below the last 7 days",
            f"الإيرادات المتوقعة للأسبوع الجاي أقل بـ {abs(rev['next_7_days_change_pct']):.0f}% من الأسبوع اللي فات",
            rev["next_7_days_change_pct"]))
    for d in days.itertuples(index=False):
        alerts.append(make_alert(
            "forecasting", "high" if abs(d.robust_z) > 2 * Z_DAY else "medium", f"revenue_{d.direction}",
            "day", d.date_day,
            f"Unusual revenue {d.direction} on {d.date_day}: {d.revenue:,.0f} vs about {d.expected_revenue:,.0f} expected",
            f"{'ارتفاع' if d.direction == 'spike' else 'انخفاض'} غير عادي في الإيرادات يوم {d.date_day}",
            d.robust_z))
    if len(inv_anom):
        alerts.append(make_alert(
            "forecasting", "medium", "unusual_invoices", "invoice", None,
            f"{len(inv_anom)} invoices are unusual (amount, discount, items or units)",
            f"{len(inv_anom)} فاتورة غير طبيعية (المبلغ أو الخصم أو عدد البنود)", len(inv_anom)))
    if len(exp_anom):
        alerts.append(make_alert(
            "forecasting", "medium", "unusual_expenses", "expense", None,
            f"{len(exp_anom)} expenses are unusually large for their category",
            f"{len(exp_anom)} مصروف كبير بشكل غير عادي بالنسبة لفئته", len(exp_anom)))

    write_gold(scores_df, "forecast_backtest")
    write_gold(forecast_df, "forecast_daily")
    write_gold(kpis, "forecast_kpis")
    write_gold(days, "anomaly_days")
    write_gold(inv_anom, "anomaly_invoices")
    write_gold(exp_anom, "anomaly_expenses")
    replace_alerts("forecasting", alerts)

    # Summary (model scores, counts and % only)
    print("\n" + "=" * 60)
    print("APP 5 - FORECASTING & ANOMALIES")
    print("=" * 60)
    print(f"Days of history: {len(y)} | horizon: {HORIZON} | backtest folds: {N_ORIGINS}")
    for series in SERIES:
        print(f"\nModel tournament - {series} (WAPE %, lower is better):")
        s = scores_df[scores_df["series"] == series]
        for r in s.itertuples(index=False):
            print(f"  {r.model:18} WAPE {r.wape_pct:6.1f}%   vs baseline {r.improvement_vs_baseline_pct:+6.1f}%")
    print("\nNext 7 days vs last 7 days:",
          {r.series: f"{r.next_7_days_change_pct:+.1f}%" for r in kpis.itertuples(index=False)})
    print(f"Anomalous days: {len(days)} | invoices: {len(inv_anom)} | expenses: {len(exp_anom)}")
    print(f"Alerts: {pd.Series([a['alert_type'] for a in alerts]).value_counts().to_dict() if alerts else {}}")
    print("\nSaved 6 tables to schema gold + alerts")


if __name__ == "__main__":
    main()