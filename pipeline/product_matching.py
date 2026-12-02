"""
product_matching.py
AI product matching (resumable, runs in batches).

Links every free-text product name written on invoices to a product in
the official catalog (silver.products).

For each distinct name:
  1. Exact key match (rules.match_key)                    -> exact_key
  2. Embeddings + pgvector: top-3 similar catalog products
  3. Very high similarity AND the same numbers             -> embedding
  4. All words of a catalog product appear in the name,
     plus extra describing words, same numbers             -> token_subset
  5. Very low similarity                                   -> no_match
  6. Otherwise a local LLM (Ollama) decides                -> llm

Each run processes at most MAX_PER_RUN names that need AI, then stops.
The next run continues where the previous one stopped.

Input : silver.products, silver.invoice_items, silver.manual_product_suggestions
Output: silver.product_vectors  (catalog embeddings + HNSW index, reused between runs)
        silver.product_mapping  (one row per distinct name)

Everything runs locally. No internet is used.
"""

import re
import time

import ollama
import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy import text
from tqdm import tqdm

from db import ENGINE, read_sql, run_sql, write_table
from rules import match_key

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

EMBED_MODEL = "bge-m3"         # turns text into vectors
LLM_MODEL = "qwen3.5:4b"       # judges the hard cases
EMBED_DIM = 1024               # bge-m3 vector size

TOP_K = 3                      # candidates per name (fewer = faster LLM)
AUTO_ACCEPT_SIMILARITY = 0.95  # accept without LLM if numbers also match
NO_MATCH_BELOW = 0.40          # below this, no catalog product is similar enough
SUBSET_MIN_WORDS = 2           # catalog name needs at least this many words for token_subset
SUBSET_CONFIDENCE = 0.90       # confidence given to token_subset matches

MAX_PER_RUN = 40               # AI names per run; the next run continues from here
CHECKPOINT_EVERY = 10          # save progress every N names
REBUILD_VECTORS = False        # True = re-embed the catalog even if vectors exist

# Memory-friendly LLM settings
LLM_OPTIONS = {
    "temperature": 0,     # same input -> same answer
    "num_ctx": 2048,      # small context window: our prompt is short, saves RAM
    "num_predict": 200,   # max answer length: our JSON is short
}


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def numbers_in(text_value):
    """All numbers in a string, sorted: 'عرض 6 قطع 2 كيلو' -> ['2', '6']"""
    return sorted(re.findall(r"\d+(?:\.\d+)?", text_value or ""))


def words_in(text_value):
    """Normalized set of words: 'تيشيرت قطن أصفر' -> {'تيشيرت', 'قطن', 'اصفر'}"""
    key = match_key(text_value)
    return set(key.split()) if key else set()


def to_pgvector(vector):
    """Python list -> pgvector text format '[0.1,0.2,...]'"""
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def embed(texts, batch_size=32, unload_after=False):
    """
    Turn a list of texts into vectors using the local embedding model.
    unload_after=True frees the model's RAM right after the last batch.
    """
    vectors = []
    starts = list(range(0, len(texts), batch_size))
    for n, i in enumerate(tqdm(starts, desc="Embedding")):
        is_last = n == len(starts) - 1
        response = ollama.embed(
            model=EMBED_MODEL,
            input=texts[i:i + batch_size],
            keep_alive=0 if (unload_after and is_last) else "5m",
        )
        vectors.extend(response["embeddings"])
    return vectors


def format_price(value):
    return "unknown" if value is None or pd.isna(value) else f"{value:.0f} EGP"


# ---------------------------------------------------------------------
# Step 1: load data
# ---------------------------------------------------------------------

def load_catalog():
    """Official catalog: one row per product."""
    df = read_sql("""
        SELECT id, name, sale_price
        FROM silver.products
        WHERE name IS NOT NULL
    """)
    df["key"] = df["name"].map(match_key)
    return df


def load_variants():
    """Every distinct product name written on invoices, with its typical price."""
    return read_sql("""
        SELECT name,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY price) AS typical_price,
               COUNT(*) AS occurrences
        FROM (
            SELECT product_name AS name, unit_sale_price AS price
            FROM silver.invoice_items
            UNION ALL
            SELECT name, unit_price
            FROM silver.manual_product_suggestions
        ) AS all_names
        WHERE name IS NOT NULL
        GROUP BY name
        ORDER BY occurrences DESC
    """)


def load_existing_mapping():
    """Rows finished in earlier runs (LLM errors are retried)."""
    try:
        existing = read_sql("SELECT * FROM silver.product_mapping")
    except Exception:
        return []
    return existing[existing["method"] != "llm_error"].to_dict("records")


# ---------------------------------------------------------------------
# Step 2: catalog embeddings -> pgvector (reused between runs)
# ---------------------------------------------------------------------

def vectors_ready(expected_count):
    """True if silver.product_vectors already holds one vector per catalog product."""
    try:
        n = read_sql("SELECT COUNT(*) AS n FROM silver.product_vectors")["n"].iloc[0]
        return int(n) == expected_count
    except Exception:
        return False


def build_vector_table(catalog):
    run_sql("CREATE EXTENSION IF NOT EXISTS vector")
    run_sql("DROP TABLE IF EXISTS silver.product_vectors")
    run_sql(f"""
        CREATE TABLE silver.product_vectors (
            product_id  INT PRIMARY KEY,
            name        TEXT,
            sale_price  DOUBLE PRECISION,
            embedding   vector({EMBED_DIM})
        )
    """)

    vectors = embed(catalog["name"].tolist())
    assert len(vectors[0]) == EMBED_DIM, f"Expected {EMBED_DIM} dims, got {len(vectors[0])}"

    rows = [
        {
            "id": int(r.id),
            "name": r.name,
            "price": None if pd.isna(r.sale_price) else float(r.sale_price),
            "emb": to_pgvector(v),
        }
        for r, v in zip(catalog.itertuples(index=False), vectors)
    ]
    with ENGINE.begin() as conn:
        conn.execute(
            text("INSERT INTO silver.product_vectors "
                 "VALUES (:id, :name, :price, CAST(:emb AS vector))"),
            rows,
        )

    run_sql("CREATE INDEX ON silver.product_vectors "
            "USING hnsw (embedding vector_cosine_ops)")


def top_candidates(vector):
    """The TOP_K catalog products closest in meaning to this vector."""
    return read_sql("""
        SELECT product_id, name, sale_price,
               1 - (embedding <=> CAST(:v AS vector)) AS similarity
        FROM silver.product_vectors
        ORDER BY embedding <=> CAST(:v AS vector)
        LIMIT :k
    """, v=to_pgvector(vector), k=TOP_K)


# ---------------------------------------------------------------------
# Step 3: token subset rule (fast, no LLM)
# ---------------------------------------------------------------------

def token_subset_match(name, candidates):
    """
    Find the candidate whose words ALL appear in the invoice name, with the
    same numbers. The invoice name may have extra describing words.
      invoice "تيشيرت قطن أطفال أصفر"  +  catalog "تيشيرت قطن"  -> match
    Returns (candidate_row, extra_words) or (None, None) if no single clear winner.
    """
    name_words = words_in(name)
    name_numbers = numbers_in(name)

    fits = []
    for c in candidates.itertuples(index=False):
        c_words = words_in(c.name)
        if (len(c_words) >= SUBSET_MIN_WORDS
                and c_words <= name_words
                and numbers_in(c.name) == name_numbers):
            fits.append((len(c_words), c, name_words - c_words))

    if not fits:
        return None, None

    fits.sort(key=lambda f: f[0], reverse=True)
    if len(fits) > 1 and fits[0][0] == fits[1][0]:
        return None, None          # two equally specific candidates -> let the LLM decide

    _, best, extra = fits[0]
    return best, " ".join(sorted(extra)) or None


# ---------------------------------------------------------------------
# Step 4: LLM judge
# ---------------------------------------------------------------------

class MatchDecision(BaseModel):
    product_id: int | None = Field(description="id of the matching candidate, or null")
    extra_detail: str | None = Field(
        default=None,
        description="words in the invoice name that the matched candidate does not mention, or null")
    confidence: float = Field(ge=0, le=1)
    reason: str


PROMPT = """You match product names for an Egyptian retail shop.
Names may be Arabic or English, may contain spelling mistakes, Arabic or English
digits, or numbers written as words (for example "ست" = 6, "تلاتة" = 3).

Name written on the invoice: "{name}"
Typical price on invoices: {price}

Catalog candidates:
{candidates}

How to decide:
1. SAME product: the same item written differently (spelling, digits vs words,
   Arabic vs English, different word order).
2. EXTRA WORDS: the invoice name has the important words of the candidate plus one
   or two extra words that only DESCRIBE it (for example color, flavor, material,
   brand, a size word, a usage note, or the seller's shorthand), and the candidate
   does not mention them. This is the SAME product. Put the extra words in extra_detail.
3. DIFFERENT TYPE: if the extra words turn it into a different kind of item
   (for example "charger" vs "car charger"), it is a DIFFERENT product.
4. CONFLICT: the invoice name and the candidate state DIFFERENT values for the same
   attribute (for example 3 pieces vs 6 pieces, yellow vs red, small vs large).
   This is a DIFFERENT product.
5. If another candidate mentions the extra detail exactly, choose that candidate instead.
6. If no candidate is the same product, return product_id = null.

Price is only a hint. The name decides.
confidence is a number between 0 and 1. reason is one short sentence.
Answer with JSON only."""


def llm_judge(name, typical_price, candidates):
    """Ask the local LLM which candidate (if any) is the same product."""
    lines = "\n".join(
        f"- product_id={c.product_id}: {c.name} (price {format_price(c.sale_price)})"
        for c in candidates.itertuples(index=False)
    )
    prompt = PROMPT.format(name=name, price=format_price(typical_price), candidates=lines)

    try:
        response = ollama.chat(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            format=MatchDecision.model_json_schema(),
            options=LLM_OPTIONS,
            think=False,
        )
        decision = MatchDecision.model_validate_json(response["message"]["content"])
    except Exception as error:
        return MatchDecision(product_id=None, confidence=0,
                             reason=f"LLM error: {error}"), "llm_error"

    # Guard: the model must pick one of the candidates, never invent an id
    if decision.product_id is not None and decision.product_id not in set(candidates["product_id"]):
        return MatchDecision(product_id=None, confidence=0,
                             reason="LLM returned an id outside the candidates"), "llm_error"

    return decision, "llm"


# ---------------------------------------------------------------------
# Step 5: run
# ---------------------------------------------------------------------

def make_row(variant, product_id, matched_name, method, confidence, similarity,
             candidate_ids, reason, extra_detail=None):
    return {
        "raw_name": variant.name,
        "name_key": match_key(variant.name),
        "occurrences": int(variant.occurrences),
        "typical_price": variant.typical_price,
        "product_id": product_id,
        "matched_name": matched_name,
        "extra_detail": extra_detail,
        "method": method,
        "confidence": round(float(confidence), 3),
        "top_similarity": round(float(similarity), 3),
        "candidate_ids": ",".join(str(c) for c in candidate_ids),
        "reason": reason,
    }


def save(results):
    df = pd.DataFrame(results)
    df["product_id"] = df["product_id"].astype("Int64")
    df["model"] = f"{EMBED_MODEL} + {LLM_MODEL}"
    # keep the original timestamp of rows done in earlier runs
    now = pd.Timestamp.now()
    if "created_at" in df.columns:
        df["created_at"] = pd.to_datetime(df["created_at"]).fillna(now)
    else:
        df["created_at"] = now
    write_table(df, "product_mapping", schema="silver")
    return df


def main():
    start = time.time()

    catalog = load_catalog()
    variants = load_variants()
    print(f"Catalog products: {len(catalog)} | Distinct invoice names: {len(variants)}")

    if REBUILD_VECTORS or not vectors_ready(len(catalog)):
        print("\nBuilding catalog vectors...")
        build_vector_table(catalog)
    else:
        print("\nCatalog vectors already exist -> reusing them")

    # Resume: keep everything finished in earlier runs
    results = load_existing_mapping()
    done = {r["raw_name"] for r in results}
    print(f"Already done in earlier runs: {len(done)}")

    # Pass 1: exact key match for names not done yet (fast, no AI)
    key_lookup = catalog.drop_duplicates("key").set_index("key")
    need_ai = []
    for v in variants.itertuples(index=False):
        if v.name in done:
            continue
        key = match_key(v.name)
        if key is not None and key in key_lookup.index:
            p = key_lookup.loc[key]
            results.append(make_row(v, int(p["id"]), p["name"], "exact_key", 1.0, 1.0, [],
                                    "same name after normalization"))
        else:
            need_ai.append(v)

    total_left = len(need_ai)
    if MAX_PER_RUN:
        need_ai = need_ai[:MAX_PER_RUN]
    print(f"Names still needing AI: {total_left} | This run: {len(need_ai)}")

    # Pass 2: embeddings -> rules -> LLM
    llm_calls = 0
    if need_ai:
        vectors = embed([v.name for v in need_ai], unload_after=True)

        for i, (v, vector) in enumerate(tqdm(list(zip(need_ai, vectors)), desc="Matching")):
            candidates = top_candidates(vector)
            best = candidates.iloc[0]
            candidate_ids = candidates["product_id"].tolist()
            similarity = float(best["similarity"])
            subset_best, subset_extra = token_subset_match(v.name, candidates)

            if similarity >= AUTO_ACCEPT_SIMILARITY and numbers_in(v.name) == numbers_in(best["name"]):
                row = make_row(v, int(best["product_id"]), best["name"], "embedding",
                               similarity, similarity, candidate_ids,
                               "very high similarity and same numbers")

            elif subset_best is not None:
                row = make_row(v, int(subset_best.product_id), subset_best.name, "token_subset",
                               SUBSET_CONFIDENCE, similarity, candidate_ids,
                               "all catalog words present, only describing words added",
                               subset_extra)

            elif similarity < NO_MATCH_BELOW:
                row = make_row(v, None, None, "no_match", 0.0, similarity, candidate_ids,
                               "no similar product in the catalog")

            else:
                llm_calls += 1
                decision, method = llm_judge(v.name, v.typical_price, candidates)
                matched = (candidates.set_index("product_id")["name"].get(decision.product_id)
                           if decision.product_id is not None else None)
                row = make_row(v, decision.product_id, matched, method,
                               decision.confidence, similarity, candidate_ids,
                               decision.reason, decision.extra_detail)

            results.append(row)
            if (i + 1) % CHECKPOINT_EVERY == 0:
                save(results)

    mapping = save(results)

    # Summary (counts only, no product names printed)
    minutes = (time.time() - start) / 60
    remaining = total_left - len(need_ai)
    ai_rows = mapping[mapping["method"] != "exact_key"]
    print("\n" + "=" * 60)
    print("SUMMARY (all runs so far)")
    print("=" * 60)
    print(mapping["method"].value_counts().to_string())
    print(f"\nMatched to a catalog product : {mapping['product_id'].notna().sum()} / {len(mapping)}")
    print(f"AI names matched             : {ai_rows['product_id'].notna().sum()} / {len(ai_rows)}")
    print(f"  ...with extra words        : {ai_rows['extra_detail'].notna().sum()}")
    print(f"LLM calls this run           : {llm_calls}")
    print(f"Time this run                : {minutes:.1f} minutes")
    print(f"\nNames still needing AI       : {remaining}"
          + ("  -> run again to continue" if remaining else "  -> ALL DONE"))
    print("\nSaved to silver.product_mapping")


if __name__ == "__main__":
    main()