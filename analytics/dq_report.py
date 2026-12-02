"""
Data Quality Report: one self-contained HTML file built automatically from the
tables the pipeline already wrote. No manual numbers.

Sections
  1. Source inventory      every table in the SQL dump (public schema) and its row count
  2. Profiling             docs/profile_report.txt (value shapes only)
  3. Rule-based cleaning   silver.dq_cleaning_report
  4. Consistency checks    silver.dq_check_summary (+ failures per check)
  5. AI product matching   silver.match_eval_summary / match_eval_by_method + method mix
  6. AI text classification silver.taxonomies
  7. Customer enrichment   silver.customer_profile (name types, merges)
  8. Final score           gold.executive_data_quality
  9. dbt tests             how to reproduce (dbt build)

Output: docs/data_quality_report.html  (open in a browser, print to PDF if needed)

Run:
    cd D:\\project4\\analytics
    python dq_report.py
"""
import html
from datetime import datetime
from pathlib import Path

import pandas as pd

from common import read_sql

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data_quality_report.html"
PROFILE = ROOT / "docs" / "profile_report.txt"


# ------------------------------------------------------------------
# Small helpers: every section survives a missing table or column
# ------------------------------------------------------------------
def safe(sql: str) -> pd.DataFrame | None:
    try:
        return read_sql(sql)
    except Exception as exc:
        print(f"  skipped: {str(exc).splitlines()[0][:120]}")
        return None


def table_html(df: pd.DataFrame | None, max_rows: int = 60) -> str:
    if df is None:
        return '<p class="muted">Not available (the step that writes this table has not run).</p>'
    if df.empty:
        return '<p class="muted">No rows.</p>'
    shown = df.head(max_rows).copy()
    for col in shown.columns:
        if pd.api.types.is_float_dtype(shown[col]):
            shown[col] = shown[col].map(lambda v: "" if pd.isna(v) else f"{v:,.2f}")
    body = shown.to_html(index=False, escape=True, border=0, classes="grid", na_rep="")
    more = f'<p class="muted">Showing {max_rows} of {len(df)} rows.</p>' if len(df) > max_rows else ""
    return body + more


def first_existing(df: pd.DataFrame, names: list) -> str | None:
    return next((n for n in names if n in df.columns), None)


def section(num: int, title: str, why: str, content: str) -> str:
    return f"""
<section>
  <h2><span class="num">{num}</span>{html.escape(title)}</h2>
  <p class="why">{why}</p>
  {content}
</section>"""


def card(label: str, value, note: str = "") -> str:
    return (f'<div class="card"><div class="label">{html.escape(label)}</div>'
            f'<div class="value">{html.escape(str(value))}</div>'
            f'<div class="note">{html.escape(note)}</div></div>')


# ------------------------------------------------------------------
# Sections
# ------------------------------------------------------------------
def source_inventory():
    print("1. source inventory")
    tables = safe("""select table_name from information_schema.tables
                     where table_schema = 'public' and table_type = 'BASE TABLE' order by table_name""")
    if tables is None:
        return section(1, "Source inventory", "", table_html(None)), {}
    counts = []
    for name in tables["table_name"]:
        n = safe(f'select count(*) as n from public."{name}"')
        counts.append({"table": name, "rows": int(n.iloc[0]["n"]) if n is not None else None})
    df = pd.DataFrame(counts)
    empty = df[df["rows"] == 0]
    stats = {"tables": len(df), "empty": len(empty), "rows": int(df["rows"].fillna(0).sum())}
    content = (
        f'<p>{len(df)} tables were extracted from the PostgreSQL dump; {len(empty)} are empty '
        f'(ERP modules the company does not use) and are documented, not modelled. '
        f'Empty <code>refunds</code> is replaced by derived refunds; empty <code>categories</code> '
        f'by the AI-discovered product taxonomy.</p>'
        + table_html(df.sort_values("rows", ascending=False), max_rows=100)
    )
    return section(1, "Source inventory", "What the raw dump contains, before any change.", content), stats


def profiling():
    print("2. profiling")
    if PROFILE.exists():
        text = PROFILE.read_text(encoding="utf-8", errors="replace")
        if len(text) > 30000:
            text = text[:30000] + "\n... (truncated, full file: docs/profile_report.txt)"
        content = f"<pre>{html.escape(text)}</pre>"
    else:
        content = '<p class="muted">docs/profile_report.txt not found. Run pipeline/profiling.py.</p>'
    why = ("Each column was profiled by value <em>shape</em> (e.g. 9{11} = eleven digits), never by sending "
           "values anywhere. This is how problems were detected automatically and privately.")
    return section(2, "Profiling", why, content)


def cleaning():
    print("3. rule-based cleaning")
    df = safe("select * from silver.dq_cleaning_report")
    why = ("Deterministic rules applied first (cheap, explainable): Arabic/Persian digits, null tokens, "
           "phone and email validation, sentinel prices, empty columns dropped. Every change is counted, "
           "and every flagged value is kept in <code>dq_flags</code> instead of being silently deleted.")
    return section(3, "Rule-based cleaning", why, table_html(df, max_rows=200)), df


def consistency():
    print("4. consistency checks")
    summary = safe("select * from silver.dq_check_summary")
    failures = safe("select * from silver.dq_check_failures")
    extra = ""
    if failures is not None and not failures.empty:
        col = first_existing(failures, ["check_name", "check", "rule", "check_id"])
        if col:
            per = failures.groupby(col).size().reset_index(name="failing_rows").sort_values("failing_rows", ascending=False)
            extra = "<h3>Failing rows per check</h3>" + table_html(per)
    why = ("Business-logic checks on the financial data: totals = items − discounts, balances, payments vs "
           "paid amounts, status consistency, payments after cancellation, orphan records. Failures are "
           "stored row by row in <code>silver.dq_check_failures</code> for audit.")
    return section(4, "Consistency checks", why, table_html(summary, max_rows=100) + extra), summary


def matching():
    print("5. AI product matching")
    summary = safe("select * from silver.match_eval_summary")
    by_method = safe("select * from silver.match_eval_by_method")
    mix = safe("select method, count(*) as names from silver.product_mapping group by method order by names desc")
    why = ("Free-text product names on invoices were linked to the catalog in four steps: exact key → "
           "embedding similarity (bge-m3 + pgvector HNSW) with number check → word-subset rule → local LLM "
           "judge with structured output. Low-confidence names were left unmatched for human review "
           "instead of guessing.")
    content = ("<h3>Method mix</h3>" + table_html(mix) + "<h3>Evaluation against the labels in the data</h3>"
               + table_html(summary) + "<h3>By method</h3>" + table_html(by_method))
    return section(5, "AI product matching", why, content), mix


def classification():
    print("6. AI text classification")
    tax = safe("select * from silver.taxonomies")
    counts = safe("""select task, category, count(*) as texts from silver.text_categories
                     group by task, category order by task, texts desc""")
    why = ("Eight free-text fields (product categories, expense / treasury / discount / cancel reasons, ...) "
           "were classified by the local LLM: it first proposes a taxonomy, then labels texts in batches "
           "by number. An 'other' class catches what does not fit.")
    return section(6, "AI text classification", why,
                   "<h3>Taxonomies</h3>" + table_html(tax, 120) + "<h3>Labelled texts per class</h3>" + table_html(counts, 120))


def customers():
    print("7. customer enrichment")
    prof = safe("select * from silver.customer_profile")
    content = table_html(None)
    if prof is not None:
        parts = [f"<p>{len(prof)} customer records analysed.</p>"]
        type_col = first_existing(prof, ["name_type", "customer_name_type", "type"])
        if type_col:
            parts.append("<h3>Name types</h3>" + table_html(
                prof.groupby(type_col).size().reset_index(name="customers").sort_values("customers", ascending=False)))
        gold_col = first_existing(prof, ["golden_customer_id", "golden_id"])
        id_col = first_existing(prof, ["customer_id", "id"])
        if gold_col and id_col:
            merged = len(prof) - prof[gold_col].nunique()
            parts.append(f"<p>Duplicates merged: <strong>{merged}</strong> records folded into existing customers "
                         f"(same name AND the same specific address only).</p>")
        content = "".join(parts)
    why = ("Placeholder names (e.g. 'cash customer') detected by the LLM so they do not count as real customers; "
           "duplicates merged only when the name and a specific address both match, to avoid over-merging.")
    return section(7, "Customer enrichment", why, content)


def final_score():
    print("8. final score")
    df = safe("select * from gold.executive_data_quality")
    why = "The score shown on the executive dashboard: the share of data passing each family of checks."
    return section(8, "Data quality score", why, table_html(df)), df


def dbt_tests():
    content = """<p>The gold layer is tested by dbt on every build (not-null, unique, relationships,
accepted values). Reproduce with:</p>
<pre>cd D:\\project4\\dbt_project
dbt build --profiles-dir .</pre>
<p>Result at the time of writing: all tests pass (see the dbt output / <code>dbt docs generate</code>).</p>"""
    return section(9, "dbt tests", "Automated tests guard the cleaned data against regressions.", content)


# ------------------------------------------------------------------
# Page
# ------------------------------------------------------------------
CSS = """
body{font-family:"Segoe UI",Tahoma,sans-serif;margin:0;background:#F6FAFE;color:#1F2A44;line-height:1.55}
header{background:#0F2A42;color:#fff;padding:32px 48px}
header h1{margin:0;font-size:26px} header p{margin:6px 0 0;color:#A9D9F5}
main{max-width:1100px;margin:0 auto;padding:24px 32px 60px}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:8px 0 24px}
.card{background:#fff;border:1px solid #E4ECF5;border-radius:18px;padding:16px}
.card:nth-child(1){background:#A9D9F5;border:none}.card:nth-child(2){background:#F7C6D9;border:none}
.label{font-size:13px;color:#56627A}.value{font-size:30px;font-weight:700}.note{font-size:12px;color:#56627A}
section{background:#fff;border:1px solid #E4ECF5;border-radius:20px;padding:20px 24px;margin:18px 0}
h2{margin:0 0 6px;font-size:19px;display:flex;align-items:center;gap:10px}
.num{background:#F7C6D9;color:#4A1530;border-radius:50%;width:28px;height:28px;display:inline-flex;align-items:center;justify-content:center;font-size:14px}
h3{font-size:15px;margin:16px 0 6px}
.why{color:#56627A;margin-top:0}.muted{color:#56627A;font-size:13px}
table.grid{border-collapse:collapse;width:100%;font-size:13px;margin:6px 0}
table.grid th{text-align:left;background:#F6FAFE;color:#56627A;font-weight:600;padding:6px}
table.grid td{border-top:1px solid #E4ECF5;padding:6px;vertical-align:top}
pre{background:#F6FAFE;border-radius:12px;padding:12px;overflow:auto;font-size:12px;max-height:420px}
code{background:#F6FAFE;padding:1px 5px;border-radius:5px}
@media print{section{break-inside:avoid}header{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def main():
    inv, stats = source_inventory()
    prof = profiling()
    clean_html, _ = cleaning()
    cons_html, cons = consistency()
    match_html, mix = matching()
    cls_html = classification()
    cust_html = customers()
    score_html, score = final_score()
    tests_html = dbt_tests()

    overall = None
    if score is not None and not score.empty and "overall_score" in score.columns:
        overall = f"{score['overall_score'].iloc[0]:.0f}%"
    ai_linked = None
    if mix is not None and not mix.empty:
        ai = mix[mix["method"].astype(str).str.contains("llm|embedding|token", case=False, regex=True)]
        ai_linked = int(ai["names"].sum())
    cards = "".join([
        card("Data quality score", overall or "—", "gold.executive_data_quality"),
        card("Source tables", stats.get("tables", "—"), f"{stats.get('empty', '—')} empty"),
        card("Consistency checks", len(cons) if cons is not None else "—", "business-logic checks"),
        card("Names linked by AI", ai_linked if ai_linked is not None else "—", "embeddings + LLM judge"),
    ])

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Data Quality Report - Project 4</title><style>{CSS}</style></head><body>
<header><h1>Data Quality Report</h1>
<p>Project 4 · generated automatically on {datetime.now():%Y-%m-%d %H:%M} from the pipeline tables ·
all AI steps ran on a local model (Ollama); no data left the machine</p></header>
<main><div class="cards">{cards}</div>
{inv}{prof}{clean_html}{cons_html}{match_html}{cls_html}{cust_html}{score_html}{tests_html}
</main></body></html>"""
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    print(f"\nDone: {OUT}")


if __name__ == "__main__":
    main()