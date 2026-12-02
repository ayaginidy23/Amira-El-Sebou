"""
text_classification.py
AI classification of free-text columns into business categories.
Batched and resumable. Covers product categories and all "reason" columns.

For each task (one text column):
  1. Discover: the LLM reads up to DISCOVERY_SAMPLE distinct values and
     proposes a small set of categories (the taxonomy). No manual lists.
  2. Classify: the LLM labels every distinct value, BATCH_SIZE values per
     call, answering only with category numbers (short answer = fast).

Each task is saved as soon as it finishes, so the script can be stopped
between tasks and run again later; finished tasks are skipped.

Input : silver.products, silver.expenses, silver.treasury_additions,
        silver.partner_transactions, silver.invoices, silver.invoice_items,
        silver.invoice_versions
Output: silver.taxonomies       (task, category, Arabic label, description)
        silver.text_categories  (task, raw value, category)

Everything runs locally. No internet is used.
"""

import time
from typing import List

import ollama
import pandas as pd
from pydantic import BaseModel, Field
from tqdm import tqdm

from db import read_sql, write_table

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

LLM_MODEL = "qwen3.5:4b"
BATCH_SIZE = 20            # values classified per LLM call
DISCOVERY_SAMPLE = 80      # most frequent values shown when discovering categories

TASKS_TO_RUN = None        # e.g. ["cancel_reason"]; None = every task not done yet
RERUN = []                 # tasks to redo even if already done

# One task per text column: where the values come from + what they are
TASKS = {
    "product_category": {
        "sql": "SELECT name AS value, COUNT(*) AS n FROM silver.products "
               "WHERE name IS NOT NULL GROUP BY name",
        "subject": "product names from an Egyptian retail shop",
        "max_categories": 12,
    },
    "expense_reason": {
        "sql": "SELECT reason AS value, COUNT(*) AS n FROM silver.expenses "
               "WHERE reason IS NOT NULL GROUP BY reason",
        "subject": "reasons for shop expenses",
        "max_categories": 10,
    },
    "treasury_reason": {
        "sql": "SELECT reason AS value, COUNT(*) AS n FROM silver.treasury_additions "
               "WHERE reason IS NOT NULL GROUP BY reason",
        "subject": "reasons for adding money to the cash treasury",
        "max_categories": 8,
    },
    "partner_reason": {
        "sql": "SELECT reason AS value, COUNT(*) AS n FROM silver.partner_transactions "
               "WHERE reason IS NOT NULL GROUP BY reason",
        "subject": "reasons business partners withdrew money",
        "max_categories": 6,
    },
    "discount_reason": {
        "sql": "SELECT discount_reason AS value, COUNT(*) AS n FROM silver.invoices "
               "WHERE discount_reason IS NOT NULL GROUP BY discount_reason",
        "subject": "reasons for giving a customer a discount",
        "max_categories": 6,
    },
    "cancel_reason": {
        "sql": "SELECT cancel_reason AS value, COUNT(*) AS n FROM silver.invoices "
               "WHERE cancel_reason IS NOT NULL GROUP BY cancel_reason",
        "subject": "reasons for cancelling an invoice",
        "max_categories": 6,
    },
    "price_override_reason": {
        "sql": "SELECT price_override_reason AS value, COUNT(*) AS n FROM silver.invoice_items "
               "WHERE price_override_reason IS NOT NULL GROUP BY price_override_reason",
        "subject": "reasons for changing a product price on an invoice",
        "max_categories": 6,
    },
    "invoice_change_reason": {
        "sql": "SELECT change_reason AS value, COUNT(*) AS n FROM silver.invoice_versions "
               "WHERE change_reason IS NOT NULL GROUP BY change_reason",
        "subject": "reasons for editing an invoice after it was created",
        "max_categories": 6,
    },
}


# ---------------------------------------------------------------------
# Response shapes (the LLM is forced to answer in these JSON formats)
# ---------------------------------------------------------------------

class Category(BaseModel):
    name: str = Field(description="short English snake_case name, e.g. rent")
    label_ar: str = Field(description="short Arabic label for dashboards")
    description: str = Field(description="one short English sentence")


class Taxonomy(BaseModel):
    categories: List[Category]


class BatchLabels(BaseModel):
    labels: List[int]


DISCOVERY_PROMPT = """Below are {n} distinct examples of {subject}.

{examples}

Propose at most {k} clear, non-overlapping business categories that cover them.
- name: short English snake_case (for example rent, salaries)
- label_ar: short Arabic label
- description: one short English sentence
- The last category must be named "other", for anything that does not fit.
Answer with JSON only."""

CLASSIFY_PROMPT = """Classify each of these {subject} into exactly one category.

Categories:
{categories}

Items:
{items}

Return JSON {{"labels": [...]}} with one category NUMBER per item,
in the same order, exactly {n} numbers.
Use the number of "other" if nothing fits."""


# ---------------------------------------------------------------------
# LLM helpers
# ---------------------------------------------------------------------

def call_llm(prompt, schema, num_ctx, num_predict):
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        format=schema.model_json_schema(),
        options={"temperature": 0, "num_ctx": num_ctx, "num_predict": num_predict},
        think=False,
    )
    return schema.model_validate_json(response["message"]["content"])


def discover_taxonomy(cfg, values):
    """Ask the LLM to propose the categories from the most frequent values."""
    sample = values.sort_values("n", ascending=False).head(DISCOVERY_SAMPLE)["value"]
    examples = "\n".join(f"- {v}" for v in sample)
    prompt = DISCOVERY_PROMPT.format(n=len(sample), subject=cfg["subject"],
                                     examples=examples, k=cfg["max_categories"])
    taxonomy = call_llm(prompt, Taxonomy, num_ctx=4096, num_predict=1200).categories

    # Clean names and make sure "other" exists exactly once, at the end
    taxonomy = [c for c in taxonomy if c.name.strip().lower() != "other"]
    for c in taxonomy:
        c.name = c.name.strip().lower().replace(" ", "_")
    taxonomy.append(Category(name="other", label_ar="أخرى", description="Does not fit any category."))
    return taxonomy


def classify_values(cfg, values, taxonomy):
    """Label every value with one category, BATCH_SIZE values per LLM call."""
    category_lines = "\n".join(f"{i}. {c.name}: {c.description}"
                               for i, c in enumerate(taxonomy, start=1))
    texts = values["value"].tolist()
    labels, methods = [], []

    for start in tqdm(range(0, len(texts), BATCH_SIZE), desc="Classifying"):
        batch = texts[start:start + BATCH_SIZE]
        items = "\n".join(f"{i}. {t}" for i, t in enumerate(batch, start=1))
        prompt = CLASSIFY_PROMPT.format(subject=cfg["subject"], categories=category_lines,
                                        items=items, n=len(batch))
        try:
            numbers = call_llm(prompt, BatchLabels, num_ctx=3072, num_predict=200).labels
        except Exception:
            numbers = []

        for i in range(len(batch)):
            n = numbers[i] if i < len(numbers) else None
            if n is not None and 1 <= n <= len(taxonomy):
                labels.append(taxonomy[n - 1])
                methods.append("llm")
            else:
                labels.append(None)
                methods.append("llm_missing")

    out = values[["value", "n"]].rename(columns={"value": "raw_value", "n": "occurrences"}).copy()
    out["category"] = [c.name if c else None for c in labels]
    out["label_ar"] = [c.label_ar if c else None for c in labels]
    out["method"] = methods
    return out


# ---------------------------------------------------------------------
# Storage helpers (each task replaces only its own rows)
# ---------------------------------------------------------------------

def load_silver(name):
    try:
        return read_sql(f"SELECT * FROM silver.{name}")
    except Exception:
        return pd.DataFrame()


def replace_task_rows(table, task, new_rows):
    old = load_silver(table)
    if len(old):
        old = old[old["task"] != task]
    write_table(pd.concat([old, new_rows], ignore_index=True), table, schema="silver")


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    existing = load_silver("text_categories")
    done = set(existing["task"]) if len(existing) else set()

    for task, cfg in TASKS.items():
        if TASKS_TO_RUN and task not in TASKS_TO_RUN:
            continue
        if task in done and task not in RERUN:
            print(f"SKIP  {task:24} (already done)")
            continue

        start = time.time()
        values = read_sql(cfg["sql"])
        if values.empty:
            print(f"SKIP  {task:24} (no values)")
            continue

        print(f"\nTASK  {task}: {len(values)} distinct values")
        taxonomy = discover_taxonomy(cfg, values)
        result = classify_values(cfg, values, taxonomy)

        tax_df = pd.DataFrame([c.model_dump() for c in taxonomy])
        tax_df.insert(0, "task", task)
        tax_df.rename(columns={"name": "category"}, inplace=True)

        result.insert(0, "task", task)
        result["model"] = LLM_MODEL
        result["created_at"] = pd.Timestamp.now()

        replace_task_rows("taxonomies", task, tax_df)
        replace_task_rows("text_categories", task, result)

        # Summary for this task: counts only
        counts = result["category"].fillna("(missing)").value_counts()
        minutes = (time.time() - start) / 60
        print(f"DONE  {task}: {len(taxonomy)} categories, {minutes:.1f} min")
        for category, n in counts.items():
            print(f"        {category:28} {n}")

    print("\nSaved: silver.taxonomies, silver.text_categories")


if __name__ == "__main__":
    main()