"""The only things the study helper can look up. Fixed queries, run as the read-only database role.

Left out on purpose: stakes the app suggests, and anything that ranks bets. Bet notes are private, so
they are never sent. Match suggestions come in kickoff order.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg

from fairline.api import services as svc
from fairline.core.config import Config
from fairline.edge import lines as L
from fairline.tracker import evidence as ev
from fairline.tracker import service as tracker

ROLE = "fairline_reader"


@contextmanager
def reader(connect: Callable[[], psycopg.Connection]) -> Iterator[psycopg.Connection]:
    """A connection that cannot write: read-only transactions, as a role with SELECT on a few tables."""
    with connect() as conn:
        conn.read_only = True
        conn.execute(f"SET ROLE {ROLE}")
        yield conn


def _r(x: float | None, n: int = 4) -> float | None:
    return None if x is None else round(float(x), n)


def _when(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def my_bets(conn, config: Config, now: datetime) -> dict:
    bets = svc.bets(conn)
    return {
        "shown": len(bets[:50]),
        "total": len(bets),
        "currency": config.settings.tracker.currency,
        "bets": [
            {
                "id": b.id, "placed": _when(b.placed_at), "bookmaker": b.bookmaker, "stake": b.stake, "price": b.price,
                "status": b.status, "profit": b.pnl, "test_bet": b.is_test,
                "legs": [
                    {
                        "match": x.label, "market": x.market, "line": x.line, "selection": x.selection,
                        "price": x.price, "sharp_chance_when_placed": _r(x.ref_fair_prob),
                        "value_when_placed": _r(x.execution_edge), "closing_chance": _r(x.close_fair_prob),
                        "clv": _r(x.clv), "result": x.result,
                    }
                    for x in b.legs
                ],
            }
            for b in bets[:50]
        ],
    }  # fmt: skip


def record(conn, config: Config, now: datetime) -> dict:
    s = tracker.summary(conn)

    def clean(v):
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items()}
        return _r(v) if isinstance(v, float) else v

    tests = [
        {"strategy": t.strategy, "kind": t.kind, "e_value": _r(t.e), "needed": ev.THRESHOLD, "days_counted": t.slates,
         "bets": t.bets, "waiting": t.waiting}
        for t in ev.evidence(conn, config)
    ]  # fmt: skip
    return {"summary": clean(s), "evidence_tests": tests, "note": "summary includes test bets; evidence tests do not"}


def suggested_lines(conn, config: Config, now: datetime) -> dict:
    x = L.build(conn, config, now)
    return {
        "as_of": _when(now),
        "minimum_value": config.settings.edge.min_ev,
        "suggestions": [
            {
                "match": s.candidate.label, "kickoff": _when(s.candidate.starts_at), "market": s.candidate.market,
                "line": s.candidate.line, "selection": s.candidate.selection, "bookmaker": s.candidate.bookmaker,
                "price": s.candidate.price, "price_after_commission": _r(s.candidate.effective_price),
                "sharp_chance": _r(s.candidate.p_ref), "value": _r(s.candidate.ev_vs_ref),
                "age": s.freshness, "odds_checked": _when(s.polled_at),
            }
            for s in x.suggestions
        ],
    }  # fmt: skip


def data_age(conn, config: Config, now: datetime) -> dict:
    x = L.build(conn, config, now)
    s = config.settings.line_lab
    return {
        "as_of": _when(now),
        "old_after_minutes": s.stale_minutes,
        "matches": [
            {"match": m.label, "competition": m.competition, "kickoff": _when(m.starts_at),
             "odds_checked": _when(m.polled_at), "age": m.freshness, "combo_odds_missing_because": m.no_combos}
            for m in x.matches
        ],
        "next_odds_checks": [{"when": _when(t), "competition": c} for t, c, _ in x.next_polls],
    }  # fmt: skip


def combo_odds(conn, config: Config, now: datetime) -> dict:
    x = L.build(conn, config, now)
    return {
        "as_of": _when(now),
        "matches": [
            {
                "match": m.label, "kickoff": _when(m.starts_at), "age": m.freshness, "goals_line": m.source_line,
                "combos": [
                    {"combo": f"{v.combo.result} + {v.combo.other}", "type": v.combo.family, "chance": _r(v.combo.p),
                     "chance_if_unrelated": _r(v.combo.p_independent), "break_even": _r(v.combo.break_even),
                     "minimum_price": _r(v.min_price), "experimental": v.experimental}
                    for v in m.combos
                ],
            }
            for m in x.matches
            if m.combos
        ][:6],
        "note": "only the next 6 matches with combo odds",
    }  # fmt: skip


LOOKUPS: dict[str, tuple[str, str, Callable]] = {
    "my_bets": ("Your logged bets", "The user's latest 50 logged bets, with results and CLV.", my_bets),
    "record": ("Your record", "Totals, return, CLV and the evidence tests for the user's bets.", record),
    "suggested_lines": ("Suggested lines", "Bookmaker prices that beat the sharp price now, in kickoff order.", suggested_lines),
    "data_age": ("Age of the odds", "How old each upcoming match's odds are, and the next odds checks.", data_age),
    "combo_odds": ("Combo odds", "Chances and break-even odds of same-match combos, next 6 matches.", combo_odds),
}  # fmt: skip

TOOLS = [
    {
        "name": name,
        "description": desc,
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    }
    for name, (_, desc, _) in LOOKUPS.items()
]
