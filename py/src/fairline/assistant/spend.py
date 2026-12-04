"""The AI's monthly spending cap.

Before each call, the most it could cost is saved as spent, under a lock. It is corrected once the
call ends. A call that fails part-way keeps the full amount, as it may have been billed.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime

import psycopg

from fairline.core.config import AssistantPrice, Config

LOCK = 7_203_009
OVERHEAD_TOKENS = 3000  # added by the service around each request; generous


class Unavailable(RuntimeError):
    """The AI cannot run now; the message is safe to show."""


def price(config: Config) -> AssistantPrice | None:
    return config.settings.assistant.prices.get(config.settings.assistant.model)


def spent(conn: psycopg.Connection, now: datetime) -> float:
    start = now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return float(
        conn.execute("SELECT coalesce(sum(cost_usd), 0) FROM study_call WHERE called_at >= %s", (start,)).fetchone()[0]
    )


def ready(conn: psycopg.Connection) -> bool:
    return conn.execute("SELECT to_regclass('public.assistant_run') IS NOT NULL").fetchone()[0]


def reason(conn: psycopg.Connection, config: Config) -> str | None:
    s = config.settings.assistant
    if not s.enabled:
        return "It is switched off. Set enabled = true under [assistant] in config/settings.toml."
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return "There is no ANTHROPIC_API_KEY in .env."
    if price(config) is None:
        return f"No price is set for {s.model} under [assistant.prices], so spending could not be capped."
    if not ready(conn):
        return "The database needs updating: run fairline db migrate."
    return None


def _plain(x):
    return x.model_dump(mode="json", exclude_none=True) if hasattr(x, "model_dump") else str(x)


def worst_cost(request: dict, p: AssistantPrice) -> float:
    """The most a request can cost. A token is at least one byte, so bytes are a safe upper limit."""
    size = len(json.dumps(request, default=_plain, ensure_ascii=False).encode()) + OVERHEAD_TOKENS
    return (size * p.input + request["max_tokens"] * p.output) / 1e6


def reserve(conn: psycopg.Connection, config: Config, amount: float, now: datetime) -> int:
    s = config.settings.assistant
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        if spent(conn, now) + amount > s.monthly_cap_usd:
            raise Unavailable("The next call could pass this month's spending cap, so it was not made.")
        i = conn.execute(
            "INSERT INTO study_call (called_at, model, cost_usd) VALUES (%s, %s, %s) RETURNING id",
            (now, s.model, amount),
        ).fetchone()[0]
    conn.commit()  # visible to other runs at once, even if this call was made inside a transaction
    return i


def settle(conn: psycopg.Connection, call_id: int, usage, p: AssistantPrice) -> float:
    """Nothing is cached, so all input is at the normal price; cache fields are counted too in case."""
    tokens_in = usage.input_tokens + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0)
    cost = (tokens_in * p.input + usage.output_tokens * p.output) / 1e6
    conn.execute(
        "UPDATE study_call SET input_tokens = %s, output_tokens = %s, cost_usd = %s, settled = TRUE WHERE id = %s",
        (tokens_in, usage.output_tokens, cost, call_id),
    )
    conn.commit()
    return cost


def release(conn: psycopg.Connection, call_id: int) -> None:
    """The service turned the request down, so it was not billed."""
    conn.execute("UPDATE study_call SET cost_usd = 0, settled = TRUE WHERE id = %s", (call_id,))
    conn.commit()


def client():
    import anthropic

    # No automatic retries: each could be billed, and only one call is set aside for.
    return anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], max_retries=0, timeout=600.0)
