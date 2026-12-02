"""
Adds an English version of the AI executive brief.

Reads gold.executive_brief (written by executive.py in Arabic), asks the same
local Ollama model to translate it, and writes the table back with three new
columns: headline_en, summary_en, actions_en (JSON list).

Only the already-written brief text goes to the model (no raw data columns),
and it runs locally, so nothing leaves the machine.

Run after every executive.py run:
    cd D:\\project4\\analytics
    python brief_english.py
"""
import json

import ollama
from pydantic import BaseModel

from common import read_sql, write_gold

FALLBACK_MODEL = "qwen2.5:3b"


class BriefEnglish(BaseModel):
    headline_en: str
    summary_en: str
    actions_en: list[str]


SYSTEM = (
    "You translate business reports from Arabic to clear professional English. "
    "Translate faithfully. Keep every number exactly as written, using Western digits. "
    "Do not add, remove or explain anything. Keep the same number of actions, in the same order."
)


def as_list(value):
    """actions_ar is stored as JSON text; accept a list too."""
    if isinstance(value, list):
        return value
    try:
        return json.loads(value) if value else []
    except (TypeError, ValueError):
        return []


def translate(row) -> BriefEnglish:
    actions = as_list(row.get("actions_ar"))
    source = {
        "headline": row.get("headline_ar") or "",
        "summary": row.get("summary_ar") or "",
        "actions": actions,
    }
    model = row.get("model") or FALLBACK_MODEL
    response = ollama.chat(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(source, ensure_ascii=False)},
        ],
        format=BriefEnglish.model_json_schema(),
        options={"temperature": 0, "num_ctx": 4096, "num_predict": 1200},
        think=False,
    )
    result = BriefEnglish.model_validate_json(response.message.content)
    # Guard: same number of actions as the Arabic brief
    if len(result.actions_en) != len(actions):
        print(f"  warning: {len(actions)} Arabic actions but {len(result.actions_en)} English")
    return result


def main():
    df = read_sql("select * from gold.executive_brief")
    if df.empty:
        print("gold.executive_brief is empty - run executive.py first")
        return

    headlines, summaries, actions = [], [], []
    for _, row in df.iterrows():
        print(f"Translating brief for week ending {row.get('week_ending')} ...")
        out = translate(row.to_dict())
        headlines.append(out.headline_en)
        summaries.append(out.summary_en)
        actions.append(json.dumps(out.actions_en, ensure_ascii=False))

    df["headline_en"] = headlines
    df["summary_en"] = summaries
    df["actions_en"] = actions
    write_gold(df, "executive_brief")
    print("Done: headline_en, summary_en, actions_en added to gold.executive_brief")


if __name__ == "__main__":
    main()