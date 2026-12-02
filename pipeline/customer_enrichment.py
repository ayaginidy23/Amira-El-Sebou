"""
customer_enrichment.py
AI enrichment of customers + careful duplicate detection.

1. Name type (LLM, batched): is each distinct customer name a real person,
   a business, or a placeholder (e.g. "cash customer", "test")?
   Placeholders must not be analysed as real customers (RFM, retention).
2. Address parsing (LLM, small batches): extract governorate and area from
   each free-text address, written in standard Arabic.
3. Duplicates (rules, no LLM). Phones and emails are all invalid, so only
   name + address are available. To avoid merging different people:
     - same name AND same SPECIFIC address -> merged into one golden customer
       (specific = contains a number AND is shared by at most MAX_SHARED_ADDRESS customers)
     - same name only                      -> possible_duplicate (flagged, NOT merged)
4. Repeat-purchase rate before and after merging (the business impact).

Input : silver.customers, silver.customer_addresses, silver.invoices
Output: silver.customer_profile   (one row per customer)
        silver.address_parsing    (raw address -> governorate, area)

Everything runs locally. No internet is used.
"""

from typing import List, Literal

import ollama
import pandas as pd
from pydantic import BaseModel

from db import read_sql, write_table
from rules import match_key

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

LLM_MODEL = "qwen3.5:4b"
NAME_BATCH_SIZE = 20        # short answers -> big batches are fine
ADDRESS_BATCH_SIZE = 8      # long Arabic answers -> small batches so JSON is not cut
MAX_SHARED_ADDRESS = 3      # an address shared by more customers does not identify anyone


# ---------------------------------------------------------------------
# Response shapes
# ---------------------------------------------------------------------

class NameTypes(BaseModel):
    types: List[Literal["person", "business", "placeholder"]]


class ParsedAddress(BaseModel):
    governorate: str | None
    area: str | None


class AddressBatch(BaseModel):
    addresses: List[ParsedAddress]


NAME_PROMPT = """For each customer name from an Egyptian shop, answer with one type:
- person      : a real person's name
- business    : a company, shop or organisation
- placeholder : a generic or test name (for example "cash customer", "customer", "test", "عميل نقدي")

Names:
{items}

Return JSON {{"types": [...]}} with exactly {n} types, in the same order."""

ADDRESS_PROMPT = """Extract the governorate and the area (district or city) from each Egyptian address.
Write them in standard Arabic (for example governorate "القاهرة", area "مدينة نصر").
Use null when the address does not say it.

Addresses:
{items}

Return JSON {{"addresses": [{{"governorate": ..., "area": ...}}, ...]}}
with exactly {n} objects, in the same order."""


# ---------------------------------------------------------------------
# LLM helpers
# ---------------------------------------------------------------------

def call_llm(prompt, schema, num_predict):
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        format=schema.model_json_schema(),
        options={"temperature": 0, "num_ctx": 3072, "num_predict": num_predict},
        think=False,
    )
    return schema.model_validate_json(response["message"]["content"])


def run_batches(values, prompt_template, schema, field, batch_size, num_predict):
    """Send values in numbered batches; return one answer per value (None if missing)."""
    answers = []
    for start in range(0, len(values), batch_size):
        batch = values[start:start + batch_size]
        items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch, start=1))
        batch_no = start // batch_size + 1
        try:
            result = getattr(call_llm(prompt_template.format(items=items, n=len(batch)),
                                      schema, num_predict), field)
            print(f"  batch {batch_no}: {len(batch)} values, {len(result)} answers")
        except Exception as error:
            result = []
            print(f"  batch {batch_no}: FAILED -> {str(error)[:150]}")
        answers += [result[i] if i < len(result) else None for i in range(len(batch))]
    return dict(zip(values, answers))


# ---------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------

def load_customers():
    customers = read_sql("SELECT id, name FROM silver.customers")
    addresses = read_sql("SELECT customer_id, address FROM silver.customer_addresses")
    orders = read_sql("""
        SELECT customer_id, COUNT(*) AS orders
        FROM silver.invoices
        WHERE status <> 'cancelled'
        GROUP BY customer_id
    """)
    df = (customers
          .merge(addresses.rename(columns={"customer_id": "id"}), on="id", how="left")
          .merge(orders.rename(columns={"customer_id": "id"}), on="id", how="left"))
    df["orders"] = df["orders"].fillna(0).astype(int)
    df["name_key"] = df["name"].map(match_key)
    df["address_key"] = df["address"].map(match_key)
    return df


# ---------------------------------------------------------------------
# Duplicates and impact
# ---------------------------------------------------------------------

def find_duplicates(df):
    df["golden_customer_id"] = df["id"]
    df["duplicate_status"] = "unique"
    df.loc[df["name_type"] == "placeholder", "duplicate_status"] = "placeholder"

    eligible = df[(df["name_type"] != "placeholder") & df["name_key"].notna()]

    # Strong: same name AND same SPECIFIC address -> merge
    with_address = eligible[eligible["address_key"].notna()].copy()
    customers_per_address = with_address.groupby("address_key")["id"].transform("count")
    specific = (with_address["address_key"].str.contains(r"\d")
                & (customers_per_address <= MAX_SHARED_ADDRESS))

    for _, group in with_address[specific].groupby(["name_key", "address_key"]):
        if len(group) > 1:
            ids = group["id"]
            df.loc[df["id"].isin(ids), "golden_customer_id"] = ids.min()
            df.loc[df["id"].isin(ids), "duplicate_status"] = "merged"

    # Weak: same name only -> flag, do not merge
    shared_name = eligible.groupby("name_key")["id"].transform("count") > 1
    weak_ids = eligible.loc[shared_name, "id"]
    df.loc[df["id"].isin(weak_ids) & (df["duplicate_status"] == "unique"),
           "duplicate_status"] = "possible_duplicate"
    return df


def repeat_rate(df, id_column):
    """Share of real customers (no placeholders) with 2+ orders."""
    real = df[df["name_type"] != "placeholder"]
    per_customer = real.groupby(id_column)["orders"].sum()
    per_customer = per_customer[per_customer > 0]
    return round(100 * (per_customer >= 2).mean(), 1), len(per_customer)


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    df = load_customers()

    names = sorted(df["name"].dropna().unique().tolist())
    print(f"1) Classifying {len(names)} distinct customer names...")
    name_types = run_batches(names, NAME_PROMPT, NameTypes, "types",
                             batch_size=NAME_BATCH_SIZE, num_predict=200)
    df["name_type"] = df["name"].map(name_types)

    addresses = sorted(df["address"].dropna().unique().tolist())
    print(f"\n2) Parsing {len(addresses)} distinct addresses...")
    parsed = run_batches(addresses, ADDRESS_PROMPT, AddressBatch, "addresses",
                         batch_size=ADDRESS_BATCH_SIZE, num_predict=1200)
    df["governorate"] = df["address"].map(lambda a: parsed[a].governorate if parsed.get(a) else None)
    df["area"] = df["address"].map(lambda a: parsed[a].area if parsed.get(a) else None)

    print("\n3) Finding duplicates...")
    before_rate, before_n = repeat_rate(df, "id")
    df = find_duplicates(df)
    after_rate, after_n = repeat_rate(df, "golden_customer_id")

    profile = df[["id", "name", "name_key", "name_type", "governorate", "area",
                  "golden_customer_id", "duplicate_status", "orders"]].rename(
        columns={"id": "customer_id"})
    profile["model"] = LLM_MODEL
    write_table(profile, "customer_profile", schema="silver")

    address_table = pd.DataFrame([
        {"raw_address": a,
         "governorate": parsed[a].governorate if parsed.get(a) else None,
         "area": parsed[a].area if parsed.get(a) else None,
         "parsed": parsed.get(a) is not None}
        for a in addresses
    ])
    write_table(address_table, "address_parsing", schema="silver")

    # Summary (counts only, no names)
    top = profile.sort_values("orders", ascending=False).iloc[0]
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print("Name types:")
    print(profile["name_type"].fillna("(no name)").value_counts().to_string())
    print(f"\nCustomer with the most orders: {top['orders']} orders "
          f"-> name_type = {top['name_type']}, status = {top['duplicate_status']}")
    print("\nDuplicate status:")
    print(profile["duplicate_status"].value_counts().to_string())
    print(f"\nAddresses parsed                    : {address_table['parsed'].sum()} / {len(address_table)}")
    print(f"Customers with a parsed governorate : {profile['governorate'].notna().sum()} / {len(profile)}")
    print(f"Distinct governorates               : {profile['governorate'].nunique()}")
    print(f"\nRepeat-purchase rate BEFORE merging : {before_rate}% of {before_n} customers")
    print(f"Repeat-purchase rate AFTER merging  : {after_rate}% of {after_n} customers")
    print("\nSaved: silver.customer_profile, silver.address_parsing")


if __name__ == "__main__":
    main()