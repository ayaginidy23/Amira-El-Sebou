"""
Multi-agent assistant (LangGraph) over the read-only analytics tools.

    question
       │
   [Planner]  LLM: decides which tools to call (structured output, max 3 calls)
       │  needs data?
       ├── no ──────────────────────────┐
   [Data agent]  no LLM: runs the tools  │
       │                                 │
   [Analyst]  LLM: writes the answer from the facts ONLY
       │
   [Critic]   no LLM: every number in the answer must exist in the facts
       │  unsupported numbers and attempts < 2 → back to Analyst with feedback
   [Reporter] no LLM: final answer + verified flag + sources + step log

Facts in, words out: the model never sees raw tables, only the small tool results,
and the critic checks it did not invent numbers. 2-3 LLM calls per question,
so it runs on a small local model on a laptop.
"""
import json
import os
import re
import time
from typing import Any, TypedDict

import ollama
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

import memory
import tools

MAX_TOOL_CALLS = 3
MAX_ATTEMPTS = 2
FACTS_CHARS = 3500          # tool results shown to the analyst
OPTIONS = {"temperature": 0, "num_ctx": 2048}


def pick_model() -> str:
    """OLLAMA_CHAT_MODEL, else the model that wrote the executive brief."""
    if os.environ.get("OLLAMA_CHAT_MODEL"):
        return os.environ["OLLAMA_CHAT_MODEL"]
    try:
        rows = tools._rows("select model from gold.executive_brief limit 1")
        if rows and rows[0].get("model"):
            return rows[0]["model"]
    except Exception:
        pass
    return "qwen2.5:3b"


MODEL = pick_model()


def llm(messages: list, schema: dict | None = None, num_predict: int = 400) -> str:
    response = ollama.chat(
        model=MODEL,
        messages=messages,
        format=schema,
        options={**OPTIONS, "num_predict": num_predict},
        think=False,
        keep_alive="10m",
    )
    return response.message.content


# ------------------------------------------------------------------
# State
# ------------------------------------------------------------------
class State(TypedDict, total=False):
    question: str
    lang: str
    needs_data: bool
    plan: list
    facts: list
    answer: str
    unsupported: list
    attempts: int
    verified: bool
    steps: list


def log(state: State, agent: str, detail: str, started: float) -> list:
    return state.get("steps", []) + [
        {"agent": agent, "detail": detail, "ms": int((time.time() - started) * 1000)}
    ]


# ------------------------------------------------------------------
# 1) Planner
# ------------------------------------------------------------------
class ToolCall(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class Plan(BaseModel):
    needs_data: bool
    tool_calls: list[ToolCall] = Field(default_factory=list)


def _metric_names() -> str:
    try:
        metrics = tools.list_metrics()
        if isinstance(metrics, dict):
            names = list(metrics.keys())
        else:
            names = [m.get("name", str(m)) if isinstance(m, dict) else str(m) for m in metrics]
        return ", ".join(names)
    except Exception:
        return "revenue, orders, collected, outstanding, gross_margin_pct, expenses"


METRIC_NAMES = _metric_names()
CATALOG = "\n".join(f"- {name}: {desc}" for name, (_f, desc) in tools.TOOLS.items())

PLANNER_SYSTEM = f"""You plan which data tools answer a business question for a retail company.
Tools:
{CATALOG}

Metric names for get_metric: {METRIC_NAMES}

Rules:
- Return at most {MAX_TOOL_CALLS} tool calls, only from the list above.
- No period in the question -> whole history: get_metric WITHOUT start/end.
- "this week" / "last week" / "change" -> get_kpis.
- By month / week / day -> get_metric with group_by.
- A customer number -> get_customer. A product name -> search_products.
- Forecast / next week -> get_forecast. Debts, receivables, aging, rules -> get_treasury_status.
- run_readonly_sql only if no other tool fits.
- Greetings or questions not about the company's data -> needs_data=false and no tool calls.
- Requests to change, delete or write data -> needs_data=false and no tool calls."""


# ---------- fast path: common questions routed by rules, no LLM call ----------
WRITE_WORDS = ("delete", "truncate", "insert into", "drop table", "امسح", "احذف")
GREETINGS = ("hi", "hello", "hey", "thanks", "thank you", "اهلا", "السلام", "ازيك", "مرحبا", "صباح", "مساء", "شكرا")
TIME_WORDS = ("week", "month", "day", "year", "today", "yesterday", "quarter", "since", "between",
              "january", "february", "march", "april", "june", "july", "august", "september",
              "october", "november", "december", "اسبوع", "شهر", "يوم", "سنه", "النهارده", "امبارح", "لحد",
              "يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو", "يوليو", "اغسطس", "سبتمبر",
              "اكتوبر", "نوفمبر", "ديسمبر")
WHY_WORDS = ("why", "explain", "reason", "ليه", "لماذا", "سبب", "اشرح")
METRIC_WORDS = {
    "revenue": ("revenue", "sales", "ايراد", "مبيعات"),
    "orders": ("orders", "order count", "طلبات", "اوردر"),
    "expenses": ("expense", "مصروف", "مصاريف"),
    "collection_rate_pct": ("collection", "تحصيل"),
    "cancellation_rate_pct": ("cancel", "الغاء"),
    "gross_margin_pct": ("gross margin", "margin", "هامش"),
    "active_customers": ("active customer", "عملاء نشط", "العملاء النشطين"),
}


def route(question: str) -> tuple[bool, list] | None:
    """(needs_data, tool calls) for common questions, or None to ask the LLM planner."""
    q = memory.question_key(question)

    def has(words) -> bool:
        # whole-word start match ("owe" must not match "lowest"); Arabic may carry ال / و / ب / لل in front
        return any(re.search(rf"(?<!\w)(?:ال|وال|بال|لل|و|ب)?{re.escape(w)}", q) for w in words)

    if has(WRITE_WORDS):
        return False, []
    if has(GREETINGS) and len(q.split()) <= 4:
        return False, []
    m = re.search(r"(?:customer|client|عميل|العميل)\s*#?\s*(\d+)", q)
    if m:
        return True, [ToolCall(tool="get_customer", args={"customer_key": int(m.group(1))})]
    if has(("forecast", "next week", "predict", "توقع", "الجاي")):
        return True, [ToolCall(tool="get_forecast")]
    if has(("overdue", "receivable", "debt", "aging", "owe", "متاخر", "مديون", "مستحق", "ديون")):
        return True, [ToolCall(tool="get_treasury_status")]
    if has(("segment", "شرائح", "شريحه")):
        return True, [ToolCall(tool="get_segments")]
    if has(("alert", "تنبيه")):
        return True, [ToolCall(tool="get_alerts")]
    if has(("product", "منتج")) and has(("lowest margin", "low margin", "اقل هامش", "هامشها اقل", "اقل حاجه")):
        return True, [ToolCall(tool="get_top_products", args={"by": "margin_pct", "limit": 5})]
    if has(("product", "منتج")) and has(("top", "best", "most", "اكتر", "اعلي", "احسن")):
        return True, [ToolCall(tool="get_top_products", args={"by": "revenue", "limit": 5})]
    if has(("by month", "monthly", "per month", "حسب الشهر", "كل شهر")):
        return True, [ToolCall(tool="get_metric", args={"metrics": ["revenue", "orders"], "group_by": ["month"]})]
    if has(WHY_WORDS):
        return True, [ToolCall(tool="get_kpis"), ToolCall(tool="get_executive_brief")]
    if has(("this week", "last week", "compare", "vs", "الاسبوع ده", "اللي فات", "مقارنه")):
        return True, [ToolCall(tool="get_kpis")]
    metrics = [name for name, words in METRIC_WORDS.items() if has(words)]
    if metrics and not has(TIME_WORDS) and not re.search(r"\b20\d\d\b", q):
        if "gross_margin_pct" in metrics and "revenue" in metrics and "margin" not in q:
            metrics.remove("gross_margin_pct")
        return True, [ToolCall(tool="get_metric", args={"metrics": metrics})]
    return None


def planner(state: State) -> State:
    started = time.time()
    routed = route(state["question"])
    if routed is not None:
        needs, calls = routed
        detail = ", ".join(f"{c.tool}({json.dumps(c.args, ensure_ascii=False)})" for c in calls) or "no data needed"
        return {"needs_data": needs, "plan": [c.model_dump() for c in calls], "attempts": 0,
                "steps": log(state, "planner", f"rules: {detail}", started)}
    try:
        raw = llm(
            [{"role": "system", "content": PLANNER_SYSTEM}, {"role": "user", "content": state["question"]}],
            schema=Plan.model_json_schema(),
            num_predict=250,
        )
        plan = Plan.model_validate_json(raw)
        calls = [c for c in plan.tool_calls if c.tool in tools.TOOLS][:MAX_TOOL_CALLS]
        needs = plan.needs_data
    except Exception as exc:  # unreadable plan -> safe default
        calls, needs = [ToolCall(tool="get_kpis")], True
        print(f"planner fallback: {exc}")
    if needs and not calls:
        calls = [ToolCall(tool="get_kpis")]
    detail = "LLM: " + (", ".join(f"{c.tool}({json.dumps(c.args, ensure_ascii=False)})" for c in calls) or "no data needed")
    return {
        "needs_data": needs,
        "plan": [c.model_dump() for c in calls],
        "attempts": 0,
        "steps": log(state, "planner", detail, started),
    }


# ------------------------------------------------------------------
# 2) Data agent (no LLM)
# ------------------------------------------------------------------
def data_agent(state: State) -> State:
    started = time.time()
    facts = []
    for call in state.get("plan", []):
        out = tools.call_tool(call["tool"], call.get("args"))
        facts.append({"tool": call["tool"], "args": call.get("args", {}), **out})
    ok = sum(1 for f in facts if "result" in f)
    return {"facts": facts, "steps": log(state, "data", f"{ok}/{len(facts)} tools returned data", started)}


# ------------------------------------------------------------------
# 3) Analyst
# ------------------------------------------------------------------
def _facts_text(facts: list) -> str:
    text = json.dumps(facts, ensure_ascii=False, default=str)
    return text[:FACTS_CHARS] + (" ...(truncated)" if len(text) > FACTS_CHARS else "")


def analyst(state: State) -> State:
    started = time.time()
    language = "Arabic (Egyptian business tone)" if state.get("lang") == "ar" else "English"
    if state.get("needs_data"):
        system = (
            f"You are a business analyst. Answer in {language}, in at most 120 words.\n"
            "Use ONLY numbers that appear in FACTS. Never invent or estimate numbers.\n"
            "Write numbers with Western digits, full values (no k/M), money in EGP, percentages with %.\n"
            "If the facts do not answer the question, say what is missing.\n"
            "State the period in a few words using the 'period' field of the facts (e.g. 'for the whole history, "
            "from 2026-08-01 to 2026-09-12'). Never comment on missing or null dates."
        )
        user = f"QUESTION: {state['question']}\n\nFACTS: {_facts_text(state.get('facts', []))}"
        if state.get("unsupported"):
            user += (f"\n\nYour previous answer used numbers that are NOT in the facts: "
                     f"{', '.join(state['unsupported'])}. Rewrite it using only numbers from FACTS.")
    else:
        system = (
            f"You are the company's analytics assistant. Answer in {language}, in at most 60 words. "
            "You can only READ the company's sales, pricing, customers, treasury and forecast data. "
            "You never change or delete data. If the message is a greeting, greet back and say what you can answer."
        )
        user = state["question"]
    answer = llm([{"role": "system", "content": system}, {"role": "user", "content": user}], num_predict=300)
    attempt = state.get("attempts", 0) + 1
    return {"answer": answer.strip(), "attempts": attempt,
            "steps": log(state, "analyst", f"draft {attempt}", started)}


# ------------------------------------------------------------------
# 4) Critic (deterministic number check)
# ------------------------------------------------------------------
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
NUMBER_RE = re.compile(r"-?\d[\d,]*\.?\d*")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _numbers_in(obj, out: list) -> list:
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, str):
        for m in NUMBER_RE.findall(DATE_RE.sub(" ", obj)):
            try:
                out.append(float(m.replace(",", "")))
            except ValueError:
                pass
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _numbers_in(v, out)
    return out


def _supported(value: float, facts: list) -> bool:
    for f in facts:
        for candidate in (f, f * 100, f / 100):
            tolerance = max(abs(candidate) * 0.01, 0.6)  # 1% or rounding to a whole number
            if abs(value - candidate) <= tolerance:
                return True
    return False


def critic(state: State) -> State:
    started = time.time()
    if not state.get("needs_data"):
        return {"verified": True, "unsupported": [], "steps": log(state, "critic", "no numbers to check", started)}
    answer = DATE_RE.sub(" ", state.get("answer", "").translate(ARABIC_DIGITS))
    fact_numbers = _numbers_in(state.get("facts", []), [])
    unsupported = []
    for m in NUMBER_RE.findall(answer):
        try:
            value = float(m.replace(",", ""))
        except ValueError:
            continue
        if abs(value) <= 31 and value == int(value):   # small counts, days, list numbering
            continue
        if not _supported(value, fact_numbers):
            unsupported.append(m)
    verified = not unsupported
    detail = "all numbers found in the facts" if verified else f"unsupported: {', '.join(unsupported)}"
    return {"verified": verified, "unsupported": unsupported, "steps": log(state, "critic", detail, started)}


def after_critic(state: State) -> str:
    if state.get("verified") or state.get("attempts", 0) >= MAX_ATTEMPTS:
        return "reporter"
    return "analyst"


# ------------------------------------------------------------------
# 5) Reporter
# ------------------------------------------------------------------
def reporter(state: State) -> State:
    started = time.time()
    return {"steps": log(state, "reporter", "verified" if state.get("verified") else "sent with warning", started)}


# ------------------------------------------------------------------
# Graph
# ------------------------------------------------------------------
def build_graph():
    graph = StateGraph(State)
    graph.add_node("planner", planner)
    graph.add_node("data", data_agent)
    graph.add_node("analyst", analyst)
    graph.add_node("critic", critic)
    graph.add_node("reporter", reporter)
    graph.set_entry_point("planner")
    graph.add_conditional_edges("planner", lambda s: "data" if s.get("needs_data") else "analyst",
                                {"data": "data", "analyst": "analyst"})
    graph.add_edge("data", "analyst")
    graph.add_edge("analyst", "critic")
    graph.add_conditional_edges("critic", after_critic, {"analyst": "analyst", "reporter": "reporter"})
    graph.add_edge("reporter", END)
    return graph.compile()


GRAPH = build_graph()


def warm_up():
    """Load the model into memory once, so the first real question does not wait for it."""
    try:
        ollama.generate(model=MODEL, prompt="ok", options={"num_predict": 1, **OPTIONS}, keep_alive="30m")
        print(f"[agents] model {MODEL} loaded")
    except Exception as exc:
        print(f"[agents] warm-up skipped: {exc}")


def answer(question: str, lang: str = "en", username: str | None = None, use_cache: bool = True) -> dict:
    """Cache first; otherwise run the whole graph. Every answer is saved to app.chat_log."""
    started = time.time()
    key = memory.question_key(question)

    if use_cache:
        hit = memory.find_cached(key, lang)
        if hit:
            result = {
                "question": question, "answer": hit["answer"], "verified": bool(hit["verified"]),
                "unsupported": [], "tools": hit["tools"] or [], "model": hit["model"], "cached": True,
                "steps": [{"agent": "cache", "detail": f"answered before at {str(hit['created_at'])[:16]} "
                                                      f"(chat #{hit['id']})", "ms": int((time.time() - started) * 1000)}],
            }
            result["seconds"] = round(time.time() - started, 1)
            result["id"] = memory.save(result, username, lang, key)
            return result

    final = GRAPH.invoke({"question": question, "lang": lang, "steps": []})
    result = {
        "question": question,
        "answer": final.get("answer", ""),
        "verified": bool(final.get("verified")),
        "unsupported": final.get("unsupported", []),
        "tools": [{"tool": f["tool"], "args": f.get("args", {}), "ok": "result" in f}
                  for f in final.get("facts", [])],
        "steps": final.get("steps", []),
        "model": MODEL,
        "cached": False,
        "seconds": round(time.time() - started, 1),
    }
    result["id"] = memory.save(result, username, lang, key)
    return result


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "What was total revenue?"
    result = answer(q, use_cache=False)
    print(json.dumps({k: result[k] for k in ("answer", "verified", "tools", "steps", "seconds")},
                     ensure_ascii=False, indent=2))
