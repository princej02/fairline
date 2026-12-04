"""Gameweeks and the legs the AI may choose from.

A gameweek is a competition's round (football-data.org's matchday), or, with no round, the fixtures
within 4 days of the first one. Only competitions we poll for odds are covered.

A leg is a match result or over/under 2.5 selection with a Pinnacle fair chance and at least one
bookmaker price from the latest odds check of that match. Exchanges are left out: they do not take accas.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import psycopg

from fairline.core.config import Config
from fairline.edge import lines as L
from fairline.edge.board import EventInfo, evaluate

GROUP_DAYS = 4
OU_LINE = 2.5


@dataclass
class Match:
    event_id: int
    label: str
    home_id: int
    away_id: int
    starts_at: datetime


@dataclass
class Gameweek:
    competition: str
    key: str  # "2026-27:14", or "2026-27:2026-12-05" with no round
    round: str | None
    first_kickoff: datetime
    matches: list[Match] = field(default_factory=list)

    def run_at(self, config: Config) -> datetime:
        return self.first_kickoff - timedelta(hours=config.settings.assistant.hours_before)


@dataclass
class Leg:
    event_id: int
    label: str
    kickoff: datetime
    market: str  # 1X2 | OU
    line: float | None
    selection: str
    sharp_chance: float
    sharp_book: str
    prices: dict[str, float]  # bookmaker -> price, as quoted
    odds_checked: datetime
    age: str  # fresh | ageing | stale

    @property
    def key(self) -> tuple:
        return (self.event_id, self.market, self.selection)

    @property
    def best(self) -> tuple[str, float]:
        return max(self.prices.items(), key=lambda kv: kv[1])


def gameweeks(conn: psycopg.Connection, config: Config, now: datetime, days: int = 10) -> list[Gameweek]:
    """Gameweeks with a match still to kick off, in the next `days` days, soonest first."""
    rows = conn.execute(
        """
        SELECT c.code, s.label, e.round, e.id, h.name || ' v ' || a.name, e.home_id, e.away_id, e.starts_at
        FROM event e JOIN season s ON s.id = e.season_id JOIN competition c ON c.id = s.competition_id
        JOIN participant h ON h.id = e.home_id JOIN participant a ON a.id = e.away_id
        WHERE c.code = ANY(%s) AND e.status = 'scheduled' AND e.starts_at > %s AND e.starts_at <= %s
        ORDER BY c.code, e.starts_at, e.id
        """,
        (config.settings.odds_api.competitions, now, now + timedelta(days=days)),
    ).fetchall()
    out: dict[tuple, Gameweek] = {}
    open_cluster: dict[str, Gameweek] = {}
    for comp, season, rnd, ev, label, h, a, ko in rows:
        m = Match(ev, label, h, a, ko)
        if rnd:
            k = (comp, f"{season}:{rnd}")
            gw = out.setdefault(k, Gameweek(comp, k[1], rnd, ko))
        else:
            gw = open_cluster.get(comp)
            if gw is None or ko - gw.first_kickoff > timedelta(days=GROUP_DAYS):
                gw = Gameweek(comp, f"{season}:{ko.astimezone(UTC).date().isoformat()}", None, ko)
                open_cluster[comp] = gw
                out[(comp, gw.key)] = gw
        gw.first_kickoff = min(gw.first_kickoff, ko)
        gw.matches.append(m)
    return sorted(out.values(), key=lambda g: (g.first_kickoff, g.competition))


def find(conn: psycopg.Connection, config: Config, competition: str, key: str, now: datetime) -> Gameweek | None:
    return next((g for g in gameweeks(conn, config, now) if (g.competition, g.key) == (competition, key)), None)


def legs(conn: psycopg.Connection, config: Config, gw: Gameweek, now: datetime) -> list[Leg]:
    """Every leg with a sharp chance and a bookmaker price, for matches not yet started."""
    s = config.settings.edge
    upcoming = [m for m in gw.matches if m.starts_at > now]
    polls = L._polls(conn, [m.event_id for m in upcoming], now)
    if not polls:
        return []
    quotes = L._quotes(conn, polls, s.live_quote_books())
    exchanges = {b.code for b in config.bookmakers.values() if b.kind == "exchange"}
    infos = [
        EventInfo(m.event_id, m.starts_at, polls[m.event_id][0], gw.key, m.label)
        for m in upcoming
        if m.event_id in polls
    ]
    cands, _ = evaluate(infos, [], quotes, s, exchanges, require_model=False)
    out: dict[tuple, Leg] = {}
    for c in cands:
        if c.bookmaker in exchanges or c.p_ref is None or c.ref_book is None:
            continue
        if not (c.market == "1X2" or (c.market == "OU" and c.line == OU_LINE)):
            continue
        k = (c.event_id, c.market, c.selection)
        polled = polls[c.event_id][0]
        leg = out.setdefault(
            k,
            Leg(c.event_id, c.label, c.starts_at, c.market, c.line, c.selection, c.p_ref, c.ref_book, {}, polled,
                L.freshness(polled, now, config)),
        )  # fmt: skip
        leg.prices[c.bookmaker] = max(c.price, leg.prices.get(c.bookmaker, 0.0))
    return sorted(out.values(), key=lambda x: (x.kickoff, x.event_id, x.market, x.selection))


def form(conn: psycopg.Connection, team_ids: list[int], now: datetime, n: int = 5) -> dict[int, list[str]]:
    """Each team's last `n` results before now, newest first, like "W 2-1 v Arsenal (H)"."""
    rows = conn.execute(
        """
        SELECT t.id, x.res FROM unnest(%s::int[]) AS t(id) CROSS JOIN LATERAL (
          SELECT CASE WHEN (e.home_id = t.id AND r.home_goals > r.away_goals)
                        OR (e.away_id = t.id AND r.away_goals > r.home_goals) THEN 'W'
                      WHEN r.home_goals = r.away_goals THEN 'D' ELSE 'L' END
                 || ' ' || CASE WHEN e.home_id = t.id THEN r.home_goals || '-' || r.away_goals
                                ELSE r.away_goals || '-' || r.home_goals END
                 || ' v ' || CASE WHEN e.home_id = t.id THEN a.name ELSE h.name END
                 || CASE WHEN e.home_id = t.id THEN ' (H)' ELSE ' (A)' END AS res
          FROM event e JOIN football_result r ON r.event_id = e.id
          JOIN participant h ON h.id = e.home_id JOIN participant a ON a.id = e.away_id
          WHERE (e.home_id = t.id OR e.away_id = t.id) AND e.starts_at < %s
          ORDER BY e.starts_at DESC LIMIT %s
        ) x
        """,
        (team_ids, now, n),
    ).fetchall()
    out: dict[int, list[str]] = defaultdict(list)
    for team, res in rows:
        out[team].append(res)
    return dict(out)


def best_book(chosen: list[Leg]) -> tuple[str | None, float | None]:
    """The one bookmaker that prices every leg, with the highest combined price."""
    books = set.intersection(*(set(lg.prices) for lg in chosen)) if chosen else set()
    best: tuple[str | None, float | None] = (None, None)
    for b in sorted(books):
        p = 1.0
        for lg in chosen:
            p *= lg.prices[b]
        if best[1] is None or p > best[1]:
            best = (b, p)
    return best
