"""P3.1 extra odds checks: one more league poll about an hour before kickoff, only where the latest prices
came close to a Line Lab suggestion. The rule and how it is judged are in docs/extra-checks-rule.md,
written before any results; the settings it uses are fingerprinted into each extra poll's log row.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg

from fairline.core.config import Config
from fairline.edge import lines as L
from fairline.edge.board import EventInfo, evaluate, select
from fairline.ingest.the_odds_api.resolve import PROVIDER

KIND = "extra"


def rule_fingerprint(config: Config) -> str:
    s, e = config.settings.odds_api, config.settings.edge
    rule = {
        "check_minutes": s.extra_check_minutes, "near_gap": s.extra_near_gap,
        "monthly_credits": s.extra_monthly_credits, "close_window_minutes": s.close_window_minutes,
        "min_ev": e.min_ev, "max_odds": e.max_odds, "devig": e.devig_method,
        "reference_books": e.reference_books, "bettable_books": e.bettable_books,
    }  # fmt: skip
    return hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()[:12]


@dataclass
class ExtraNeed:
    competition: str
    sport: str
    why: dict[int, float] = field(default_factory=dict)  # event -> best value on its latest prices


def spent(conn: psycopg.Connection, since: datetime, now: datetime) -> int:
    """Credits spent on extra checks since `since` (the month's start)."""
    return conn.execute(
        "SELECT coalesce(sum((stats->>'credits')::int), 0) FROM ingestion_run "
        "WHERE source = %s AND stats->>'kind' = %s AND started_at >= %s AND started_at <= %s",
        (PROVIDER, KIND, since, now),
    ).fetchone()[0]


def best_values(conn: psycopg.Connection, config: Config, events: list[tuple], now: datetime) -> dict[int, float]:
    """event -> best value at a bettable book against the sharp price, on its latest prices, whatever their
    age. Same selection rules as Line Lab, with the threshold lowered to min_ev - extra_near_gap."""
    s = config.settings.edge
    polls = L._polls(conn, [e[0] for e in events], now)
    if not polls:
        return {}
    quotes = L._quotes(conn, polls, s.live_quote_books())
    infos = [
        EventInfo(ev, ko, polls[ev][0], ko.astimezone(L.LONDON).date().isoformat(), label)
        for ev, label, _, ko in events
        if ev in polls
    ]
    exchanges = {b.code for b in config.bookmakers.values() if b.kind == "exchange"}
    cands, _ = evaluate(
        infos, [], {k: v for k, v in quotes.items() if k[0] in polls}, s, exchanges, require_model=False
    )
    floor = s.min_ev - config.settings.odds_api.extra_near_gap
    picks = select(cands, s, prob_of=lambda c: c.p_ref, keep=lambda c: c.bookmaker != c.ref_book, min_ev=floor)
    return {p.candidate.event_id: p.ev for p in picks}


def plan(
    conn: psycopg.Connection, config: Config, now: datetime, last_poll: dict[str, datetime | None]
) -> list[ExtraNeed]:
    """Leagues due an extra check now (rules 1-4 of the doc; the budget is checked by the caller)."""
    s = config.settings.odds_api
    if s.extra_monthly_credits <= 0:
        return []
    early, late = timedelta(minutes=s.close_window_minutes), timedelta(minutes=s.extra_check_minutes)
    events = L._events(conn, s.competitions, now + early, now + late)
    if not events:
        return []
    papered = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT event_id FROM paper_pick WHERE event_id = ANY(%s)", ([e[0] for e in events],)
        )
    }
    sport = {c: config.competition(c).provider_code(PROVIDER) for c in s.competitions}
    due = []
    for e in events:
        ev, _, comp, ko = e
        last = last_poll.get(sport[comp])
        if ev in papered or (last is not None and last >= ko - late):
            continue
        due.append(e)
    values = best_values(conn, config, due, now)
    needs: dict[str, ExtraNeed] = {}
    for ev, _, comp, _ in due:
        if ev in values:
            needs.setdefault(comp, ExtraNeed(comp, sport[comp])).why[ev] = round(values[ev], 4)
    return list(needs.values())


def report(conn: psycopg.Connection, since: datetime | None = None) -> list[dict]:
    """The doc's measure: odds checks, credits and new paper picks per credit, by kind of check."""
    rows = conn.execute(
        """
        WITH polls AS (
          SELECT stats->>'kind' AS kind, (stats->>'credits')::int AS credits, (stats->>'polled_at')::timestamptz AS at,
                 stats->'quoted' AS quoted
          FROM ingestion_run
          WHERE source = %(src)s AND status = 'ok' AND scope LIKE 'odds:%%' AND stats ? 'credits'
            AND (%(since)s::timestamptz IS NULL OR started_at >= %(since)s)
        )
        SELECT p.kind, count(*), sum(p.credits),
               (SELECT count(*) FROM paper_pick k JOIN polls q ON q.at = k.polled_at AND q.quoted ? k.event_id::text
                WHERE q.kind = p.kind)
        FROM polls p GROUP BY p.kind ORDER BY p.kind
        """,
        {"src": PROVIDER, "since": since},
    ).fetchall()
    return [
        {"kind": k, "checks": n, "credits": int(c or 0), "picks": picks, "per_credit": picks / c if c else None}
        for k, n, c, picks in rows
    ]


def measure_since(conn: psycopg.Connection) -> datetime | None:
    """The doc's comparison period: from the first extra check, else from the first paper pick."""
    return conn.execute(
        "SELECT coalesce((SELECT min(started_at) FROM ingestion_run WHERE source = %s AND stats->>'kind' = %s), "
        "(SELECT min(saved_at) FROM paper_pick))",
        (PROVIDER, KIND),
    ).fetchone()[0]
