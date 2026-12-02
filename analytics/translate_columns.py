"""
Adds English versions of Arabic text columns in gold tables.

For every column listed in CONFIG (e.g. persona_ar) it creates the matching
English column (persona_en). Only the DISTINCT text values are translated,
in batches, by the local Ollama model, so repeated labels cost nothing.
Nothing leaves the machine, and only AI-written / label text is sent
(no raw data columns, no names, no amounts).

The backend reads tables with SELECT *, so the new *_en columns reach the
frontend automatically; pages show *_en in English and *_ar in Arabic.

Run after the scripts that write these tables (customers.py, treasury.py,
forecasting.py):
    cd D:\\project4\\analytics
    python translate_columns.py
"""
import json

import ollama
from pydantic import BaseModel

from common import read_sql, write_gold

# table -> Arabic text columns to translate
CONFIG = {
    "customers_segments": ["persona_ar", "description_ar", "recommended_action_ar"],
    "treasury_invoice_status": ["explanation_ar"],
    "anomaly_days": ["explanation_ar"],
}
BATCH_SIZE = 8
FALLBACK_MODEL = "qwen2.5:3b"

SYSTEM = (
    "You translate short Arabic business texts into clear professional English. "
    "You get a JSON list of texts. Return the translations in the SAME order and the SAME count. "
    "Translate faithfully, keep numbers as written using Western digits, add nothing."
)


class Translations(BaseModel):
    translations: list[str]


def pick_model() -> str:
    """Use the same local model that wrote the executive brief."""
    try:
        df = read_sql("select model from gold.executive_brief limit 1")
        if not df.empty and df.iloc[0]["model"]:
            return df.iloc[0]["model"]
    except Exception:
        pass
    return FALLBACK_MODEL


def ask(model: str, texts: list[str]) -> list[str]:
    response = ollama.chat(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(texts, ensure_ascii=False)},
        ],
        format=Translations.model_json_schema(),
        options={"temperature": 0, "num_ctx": 4096, "num_predict": 1500},
        think=False,
    )
    return Translations.model_validate_json(response.message.content).translations


def translate_all(model: str, texts: list[str]) -> dict:
    """Distinct Arabic text -> English. Falls back to one-by-one if a batch count does not match."""
    result = {}
    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i:i + BATCH_SIZE]
        out = ask(model, batch)
        if len(out) != len(batch):
            print(f"    batch count mismatch ({len(out)} vs {len(batch)}) - translating one by one")
            out = [(ask(model, [text]) or [""])[0] for text in batch]
        result.update(zip(batch, out))
        print(f"    {min(i + BATCH_SIZE, len(texts))}/{len(texts)}")
    return result


def main():
    model = pick_model()
    print(f"Model: {model}")
    for table, columns in CONFIG.items():
        try:
            df = read_sql(f"select * from gold.{table}")
        except Exception as exc:
            print(f"- {table}: skipped ({exc.__class__.__name__})")
            continue
        print(f"- {table}: {len(df)} rows")
        for col in columns:
            if col not in df.columns:
                print(f"  {col}: column not found, skipped")
                continue
            values = sorted({v for v in df[col].dropna().astype(str) if v.strip()})
            print(f"  {col}: {len(values)} distinct texts")
            mapping = translate_all(model, values) if values else {}
            df[col.replace("_ar", "_en")] = df[col].map(mapping)
        write_gold(df, table)
    print("Done.")


if __name__ == "__main__":
    main()