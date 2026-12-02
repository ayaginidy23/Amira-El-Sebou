"""
product_matching_batch.py
Fast finish for AI product matching.

The remaining names each appear on only one invoice line. Instead of one
LLM call per name, the LLM judges them in GROUPS (GROUP_SIZE names per call),
which cuts the number of calls by about 8x.

Rules first, exactly like product_matching.py:
  exact_key -> embedding (>= 0.95, same numbers) -> token_subset -> no_match
Only the names left after the rules are sent to the LLM in groups.

Reuses all functions from product_matching.py. Resumable: progress is saved
after every group, and names with errors are retried on the next run.

Input : silver.products, silver.invoice_items, silver.manual_product_suggestions,
        silver.product_vectors, silver.product_mapping
Output: silver.product_mapping (new rows added, method = llm_batch)
"""

import time
from typing import List

import ollama
from pydantic import BaseModel
from tqdm import tqdm

from product_matching import (
    AUTO_ACCEPT_SIMILARITY, LLM_MODEL, NO_MATCH_BELOW, SUBSET_CONFIDENCE,
    embed, format_price, load_catalog, load_existing_mapping, load_variants,
    make_row, numbers_in, save, token_subset_match, top_candidates,
)
from rules import match_key

# ---------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------

GROUP_SIZE = 4            # names judged per LLM call
BATCH_CONFIDENCE = 0.75   # fixed confidence for group decisions (no per-item score)


# ---------------------------------------------------------------------
# Group LLM judge
# ---------------------------------------------------------------------

class GroupChoices(BaseModel):
    choices: List[int | None]


PROMPT = """You match product names for an Egyptian retail shop.
Names may be Arabic or English, with spelling mistakes, Arabic or English digits,
or numbers written as words ("ست" = 6, "تلاتة" = 3).

For EACH numbered item below, choose the product_id of the candidate that is the
SAME product, or null if none is.

Rules:
- Same item written differently = SAME.
- Extra words that only describe it (color, flavor, material, brand, size word) = SAME.
- Extra words that make it a different kind of item = DIFFERENT.
- Different quantity, pack size, size or color than the candidate states = DIFFERENT.
- Price is only a hint. The name decides.

Items:
{items}

Return JSON {{"choices": [...]}} with exactly {n} values
(a product_id or null), one per item, in the same order."""


def judge_group(group):
    """
    group: list of (variant, candidates) pairs.
    Returns one (product_id, matched_name, method, reason) per pair.
    """
    blocks = []
    for i, (v, candidates) in enumerate(group, start=1):
        lines = "\n".join(f"   - product_id={c.product_id}: {c.name}"
                          for c in candidates.itertuples(index=False))
        blocks.append(f'{i}. "{v.name}" (price {format_price(v.typical_price)})\n{lines}')
    prompt = PROMPT.format(items="\n".join(blocks), n=len(group))

    try:
        response = ollama.chat(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            format=GroupChoices.model_json_schema(),
            options={"temperature": 0, "num_ctx": 3072, "num_predict": 120},
            think=False,
        )
        choices = GroupChoices.model_validate_json(response["message"]["content"]).choices
    except Exception:
        choices = []

    decisions = []
    for i, (_, candidates) in enumerate(group):
        if i >= len(choices):
            decisions.append((None, None, "llm_error", "no answer for this item"))
            continue
        pid = choices[i]
        if pid is None:
            decisions.append((None, None, "llm_batch", "no candidate is the same product"))
        elif pid in set(candidates["product_id"]):
            name = candidates.set_index("product_id")["name"][pid]
            decisions.append((int(pid), name, "llm_batch", "group LLM decision"))
        else:
            decisions.append((None, None, "llm_error", "LLM returned an id outside the candidates"))
    return decisions


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():
    start = time.time()

    catalog = load_catalog()
    variants = load_variants()
    results = load_existing_mapping()
    done = {r["raw_name"] for r in results}

    # Names not finished yet (exact key matches are resolved immediately)
    key_lookup = catalog.drop_duplicates("key").set_index("key")
    remaining = []
    for v in variants.itertuples(index=False):
        if v.name in done:
            continue
        key = match_key(v.name)
        if key is not None and key in key_lookup.index:
            p = key_lookup.loc[key]
            results.append(make_row(v, int(p["id"]), p["name"], "exact_key", 1.0, 1.0, [],
                                    "same name after normalization"))
        else:
            remaining.append(v)

    print(f"Already done: {len(done)} | Remaining: {len(remaining)}")
    if not remaining:
        save(results)
        print("ALL DONE")
        return

    # Rules first (no LLM)
    vectors = embed([v.name for v in remaining], unload_after=True)
    queue, by_rules = [], 0
    for v, vector in zip(remaining, vectors):
        candidates = top_candidates(vector)
        best = candidates.iloc[0]
        candidate_ids = candidates["product_id"].tolist()
        similarity = float(best["similarity"])
        subset_best, subset_extra = token_subset_match(v.name, candidates)

        if similarity >= AUTO_ACCEPT_SIMILARITY and numbers_in(v.name) == numbers_in(best["name"]):
            results.append(make_row(v, int(best["product_id"]), best["name"], "embedding",
                                    similarity, similarity, candidate_ids,
                                    "very high similarity and same numbers"))
            by_rules += 1
        elif subset_best is not None:
            results.append(make_row(v, int(subset_best.product_id), subset_best.name, "token_subset",
                                    SUBSET_CONFIDENCE, similarity, candidate_ids,
                                    "all catalog words present, only describing words added",
                                    subset_extra))
            by_rules += 1
        elif similarity < NO_MATCH_BELOW:
            results.append(make_row(v, None, None, "no_match", 0.0, similarity, candidate_ids,
                                    "no similar product in the catalog"))
            by_rules += 1
        else:
            queue.append((v, candidates, similarity, candidate_ids))

    save(results)
    print(f"Decided by rules: {by_rules} | Sent to the LLM in groups: {len(queue)} "
          f"({-(-len(queue) // GROUP_SIZE)} calls)")

    # LLM in groups, saving after every group
    for g in tqdm(range(0, len(queue), GROUP_SIZE), desc="LLM groups"):
        group = queue[g:g + GROUP_SIZE]
        decisions = judge_group([(v, c) for v, c, _, _ in group])
        for (v, _, similarity, ids), (pid, name, method, reason) in zip(group, decisions):
            confidence = BATCH_CONFIDENCE if pid is not None else 0.0
            results.append(make_row(v, pid, name, method, confidence, similarity, ids, reason))
        save(results)

    mapping = save(results)

    # Summary (counts only)
    errors = int((mapping["method"] == "llm_error").sum())
    print("\n" + "=" * 60)
    print("SUMMARY (all runs)")
    print("=" * 60)
    print(mapping["method"].value_counts().to_string())
    print(f"\nMatched to a catalog product : {mapping['product_id'].notna().sum()} / {len(mapping)}")
    print(f"Time this run                : {(time.time() - start) / 60:.1f} minutes")
    print(f"\nLLM errors to retry          : {errors}"
          + ("  -> run again to retry them" if errors else "  -> ALL DONE"))


if __name__ == "__main__":
    main()