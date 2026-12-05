"""Gameweeks and the legs the AI may choose from.

A gameweek is a competition's round (football-data.org's matchday), or, with no round, the fixtures
within 4 days of the first one. Only competitions we poll for odds are covered.

A leg is a selection with a chance from Pinnacle and, where we have them, bookmaker prices:
- priced: match result and over/under 2.5, with Pinnacle's fair chance and the bookmakers' prices from the
  latest odds check. Exchanges are left out: they do not take accas.
- you price it: double chance and draw no bet (exact, from Pinnacle's match odds), and both teams to score
  and over/under 1.5 and 3.5 (estimates from the score grid fitted to Pinnacle, as Line Lab's combos). We
  have no bookmaker prices for these, so the person checks the price; fair odds are shown instead.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import numpy as np
import psycopg

from fairline.core.config import Config
from fairline.edge import lines as L
from fairline.edge.board import EventInfo, evaluate

GROUP_DAYS = 4
OU_LINE = 2.5
# AI-facing market codes -> (market, line) as stored and settled
CODES = {"1X2": ("1X2", None), "OU2.5": ("OU", 2.5), "OU1.5": ("OU", 1.5), "OU3.5": ("OU", 3.5),
         "DC": ("DC", None), "DNB": ("DNB", None), "BTTS": ("BTTS", None)}  # fmt: skip
SELECTIONS = {"1X2": ("home", "draw", "away"), "OU": ("over", "under"), "DC": ("home_draw", "draw_away", "home_away"),
              "DNB": ("home", "away"), "BTTS": ("yes", "no")}  # fmt: skip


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
    prices: dict[str, float]  # bookmaker -> price, as quoted; empty when the person prices it
    odds_checked: datetime
    age: str  # fresh | ageing | stale
    source: str = "pinnacle"  # pinnacle (exact) | score_grid (an estimate)

    @property
    def code(self) -> str:
        return f"OU{self.line:g}" if self.market == "OU" else self.market

    @property
    def key(self) -> tuple:
        return (self.event_id, self.code, self.selection)

    @property
    def best(self) -> tuple[str | None, float | None]:
        return max(self.prices.items(), key=lambda kv: kv[1]) if self.prices else (None, None)

    @property
    def fair_odds(self) -> float:
        return 1 / self.sharp_chance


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
    for lg in derived(conn, config, list(out.values())):
        out.setdefault(lg.key, lg)
    return sorted(out.values(), key=lambda x: (x.kickoff, x.event_id, x.code, x.selection))


def match_odds(options: list[Leg]) -> dict[int, dict[str, float]]:
    """event -> Pinnacle's fair home/draw/away chances, where all three are known."""
    out: dict[int, dict[str, float]] = defaultdict(dict)
    for lg in options:
        if lg.market == "1X2" and lg.source == "pinnacle":
            out[lg.event_id][lg.selection] = lg.sharp_chance
    return {ev: p for ev, p in out.items() if len(p) == 3}


def derived(conn: psycopg.Connection, config: Config, priced: list[Leg]) -> list[Leg]:
    """Legs we have no bookmaker prices for, with a chance from Pinnacle (exact) or the score grid (estimate)."""
    from fairline.tracker.combo import grid_at  # the tracker imports assistant code indirectly

    first = {}
    for lg in priced:
        first.setdefault(lg.event_id, lg)
    out = []
    for ev, p in match_odds(priced).items():
        b = first[ev]

        def leg(market, line, sel, chance, source="pinnacle", b=b):
            return Leg(b.event_id, b.label, b.kickoff, market, line, sel, chance, b.sharp_book, {}, b.odds_checked,
                       b.age, source)  # fmt: skip

        out += [leg("DC", None, "home_draw", p["home"] + p["draw"]), leg("DC", None, "draw_away", p["draw"] + p["away"]),
                leg("DC", None, "home_away", p["home"] + p["away"])]  # fmt: skip
        out += [leg("DNB", None, s, p[s] / (p["home"] + p["away"])) for s in ("home", "away")]
        g = grid_at(conn, config, ev, b.odds_checked, closing=False)
        if isinstance(g, str):
            continue
        m = g.matrix
        hg, ag = np.indices(m.shape)
        btts = float(m[(hg > 0) & (ag > 0)].sum())
        out += [leg("BTTS", None, "yes", btts, "score_grid"), leg("BTTS", None, "no", 1 - btts, "score_grid")]
        for line in (1.5, 3.5):
            over = float(m[hg + ag > line].sum())
            out += [leg("OU", line, "over", over, "score_grid"), leg("OU", line, "under", 1 - over, "score_grid")]
    return [lg for lg in out if 0.01 < lg.sharp_chance < 0.99]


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
    """The one bookmaker that prices every leg, with the highest combined price. None when a leg has no
    prices (the person prices it)."""
    books = set.intersection(*(set(lg.prices) for lg in chosen)) if chosen else set()
    best: tuple[str | None, float | None] = (None, None)
    for b in sorted(books):
        p = 1.0
        for lg in chosen:
            p *= lg.prices[b]
        if best[1] is None or p > best[1]:
            best = (b, p)
    return best
