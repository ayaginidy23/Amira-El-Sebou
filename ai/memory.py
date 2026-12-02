"""
The assistant's memory in PostgreSQL (table app.chat_log).

- save()        every question, answer, tools, agent steps, timing, user  -> audit trail
- find_cached() the same question (normalized) answered and verified in the last
                24 hours, and not thumbed down -> returned instantly
- set_feedback() thumbs up / down from the user
- history()      a user's own past questions (the assistant page shows them)
- recent(), stats() for the admin page

Runs as `chatbot_writer`: it can read and add chat rows and change only the
feedback columns. It cannot touch business data or users.
If the app schema is missing, the assistant still works, just without memory.
"""
import json
import os
import re

from sqlalchemy import create_engine, text

WRITER_URL = os.environ.get(
    "CHATBOT_WRITER_URL", "postgresql+psycopg2://chatbot_writer:chatbot_writer_pw@localhost:4357/project4"
)
ENGINE = create_engine(WRITER_URL, pool_pre_ping=True)
CACHE_HOURS = 24

_ARABIC = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4", "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
})
_TASHKEEL = re.compile(r"[ؗ-ًؚ-ْـ]")


def question_key(question: str) -> str:
    """Lowercase, unify Arabic letter forms and digits, drop punctuation and extra spaces."""
    q = _TASHKEEL.sub("", question.lower().translate(_ARABIC))
    q = re.sub(r"[^\w\s]", " ", q)
    return " ".join(q.split())


def _warn(exc: Exception):
    print(f"[memory] disabled for this call: {str(exc).splitlines()[0][:150]}")


def find_cached(key: str, lang: str) -> dict | None:
    try:
        with ENGINE.connect() as conn:
            row = conn.execute(
                text("""
                    select id, answer, verified, tools, steps, model, created_at
                    from app.chat_log
                    where question_key = :k and lang = :l and verified and not cached
                      and coalesce(feedback, 0) >= 0
                      and created_at > now() - make_interval(hours => :h)
                    order by created_at desc limit 1
                """),
                {"k": key, "l": lang, "h": CACHE_HOURS},
            ).mappings().first()
        return dict(row) if row else None
    except Exception as exc:
        _warn(exc)
        return None


def save(result: dict, username: str | None, lang: str, key: str) -> int | None:
    try:
        with ENGINE.begin() as conn:
            return conn.execute(
                text("""
                    insert into app.chat_log
                        (username, lang, question, question_key, answer, verified, cached,
                         tools, steps, model, seconds)
                    values (:u, :l, :q, :k, :a, :v, :c, cast(:t as jsonb), cast(:s as jsonb), :m, :sec)
                    returning id
                """),
                {"u": username, "l": lang, "q": result["question"], "k": key, "a": result["answer"],
                 "v": result["verified"], "c": result.get("cached", False),
                 "t": json.dumps(result.get("tools", []), ensure_ascii=False),
                 "s": json.dumps(result.get("steps", []), ensure_ascii=False),
                 "m": result.get("model"), "sec": result.get("seconds")},
            ).scalar_one()
    except Exception as exc:
        _warn(exc)
        return None


def set_feedback(chat_id: int, value: int) -> bool:
    with ENGINE.begin() as conn:
        done = conn.execute(
            text("update app.chat_log set feedback = :v, feedback_at = now() where id = :id"),
            {"v": 1 if value > 0 else -1, "id": int(chat_id)},
        ).rowcount
    return bool(done)


def history(username: str, limit: int = 30) -> list:
    """One user's own past questions with full answers, newest first."""
    with ENGINE.connect() as conn:
        rows = conn.execute(
            text("""
                select id, created_at, lang, question, answer, verified, cached, tools, steps,
                       model, seconds, feedback
                from app.chat_log where username = :u
                order by created_at desc limit :n
            """),
            {"u": username, "n": int(limit)},
        ).mappings().all()
    return [dict(r) for r in rows]


def recent(limit: int = 100) -> list:
    with ENGINE.connect() as conn:
        rows = conn.execute(
            text("""
                select id, created_at, username, lang, question, left(answer, 300) as answer,
                       verified, cached, seconds, feedback, model
                from app.chat_log order by created_at desc limit :n
            """),
            {"n": int(limit)},
        ).mappings().all()
    return [dict(r) for r in rows]


def stats() -> dict:
    with ENGINE.connect() as conn:
        row = conn.execute(text("""
            select count(*)                                                     as questions,
                   count(distinct username)                                     as users,
                   round(100.0 * avg(case when verified then 1 else 0 end), 1)  as verified_pct,
                   round(100.0 * avg(case when cached then 1 else 0 end), 1)    as cache_hit_pct,
                   round(percentile_cont(0.5) within group (order by seconds) filter (where not cached)::numeric, 1)
                                                                                as median_seconds,
                   count(*) filter (where feedback = 1)                         as thumbs_up,
                   count(*) filter (where feedback = -1)                        as thumbs_down
            from app.chat_log
        """)).mappings().first()
    return dict(row)
