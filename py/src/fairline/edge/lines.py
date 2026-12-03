"""Line Lab: suggestions and combo odds from the latest odds poll.

Everything for a match comes from one poll (the latest that priced it), so a book's price is never
compared with a sharp price from another time. Age is counted from that poll, not from the book's
own last-update time, which can be old only because the price has not moved.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from fairline.core.config import Config
from fairline.edge import combos as C
from fairline.edge.board import Candidate, EventInfo, evaluate, select
from fairline.edge.data import open_by_event, open_exposure_pct
from fairline.edge.devig import IncompleteMarket, Quote, Snapshot, devig
from fairline.edge.kelly import Stake, binary_outcome, full_kelly, size
from fairline.edge.optimize import Bet, choose, round_down
from fairline.ingest.the_odds_api.derive import config_for, latest_rho
from fairline.ingest.the_odds_api.planner import Fixture, simulate
from fairline.ingest.the_odds_api.poll import last_polls, line_key
from fairline.ingest.the_odds_api.resolve import PROVIDER
from fairline.models.football import market_grid as G
from fairline.models.football.implied import NoFit

LONDON = ZoneInfo("Europe/London")
TESTED_LINE = 2.5


@dataclass
class ComboView:
    combo: C.Combo
    min_price: float
    experimental: bool


@dataclass
class MatchView:
    event_id: int
    label: str
    competition: str
    starts_at: datetime
    polled_at: datetime | None
    freshness: str  # fresh | ageing | stale | none
    source_line: float | None = None
    max_gap: float | None = None
    combos: list[ComboView] = field(default_factory=list)
    no_combos: str | None = None  # why there are none


@dataclass
class Suggestion:
    candidate: Candidate
    competition: str
    polled_at: datetime
    freshness: str
    stake: Stake
    amount: float  # money, rounded down; 0 when it rounds to nothing


@dataclass(frozen=True)
class TypedPrice:
    """A Bet Builder price you typed in."""

    event_id: int
    family: str
    result: str
    other: str
    price: float


@dataclass
class ComboPick:
    match: MatchView
    view: ComboView
    price: float
    stake: Stake
    amount: float
    instead_of_single: bool


@dataclass
class Lines:
    now: datetime
    suggestions: list[Suggestion]
    combo_picks: list[ComboPick]
    matches: list[MatchView]
    next_polls: list[tuple[datetime, str, str]]  # (time, competition, kind), before any budget skip


def freshness(polled_at: datetime | None, now: datetime, config: Config) -> str:
    s = config.settings.line_lab
    if polled_at is None:
        return "none"
    age = (now - polled_at).total_seconds() / 60
    return "fresh" if age < s.fresh_minutes else "ageing" if age < s.stale_minutes else "stale"


def _events(conn, comps: list[str], now: datetime, until: datetime) -> list[tuple]:
    return conn.execute(
        """
        SELECT e.id, h.name || ' v ' || a.name, c.code, e.starts_at
        FROM event e JOIN season s ON s.id = e.season_id JOIN competition c ON c.id = s.competition_id
        JOIN participant h ON h.id = e.home_id JOIN participant a ON a.id = e.away_id
        WHERE c.code = ANY(%s) AND e.status = 'scheduled' AND e.starts_at > %s AND e.starts_at <= %s
        ORDER BY e.starts_at, e.id
        """,
        (comps, now, until),
    ).fetchall()


def _polls(conn, ids: list[int], now: datetime) -> dict[int, tuple[datetime, set[str]]]:
    """event -> (time, keys priced) of the latest poll that priced it."""
    rows = conn.execute(
        """
        SELECT DISTINCT ON (q.key) q.key::bigint, (r.stats->>'polled_at')::timestamptz, q.value
        FROM ingestion_run r CROSS JOIN LATERAL jsonb_each(coalesce(r.stats->'quoted', '{}'::jsonb)) q
        WHERE r.source = %s AND r.status = 'ok' AND r.scope LIKE 'odds:%%' AND q.key = ANY(%s)
          AND (r.stats->>'polled_at')::timestamptz <= %s
        ORDER BY q.key, (r.stats->>'polled_at')::timestamptz DESC
        """,
        (PROVIDER, [str(i) for i in ids], now),
    ).fetchall()
    return {r[0]: (r[1], set(r[2])) for r in rows}


def _quotes(conn, polls: dict[int, tuple[datetime, set[str]]], books: list[str]) -> dict:
    """(event, market, line) -> quotes exactly as that poll priced them."""
    ids = list(polls)
    rows = conn.execute(
        """
        WITH d AS (SELECT * FROM unnest(%s::bigint[], %s::timestamptz[]) AS d(event_id, polled_at)),
        q AS (
          SELECT o.event_id, m.code AS market, m.line, b.code AS book, o.selection, o.price, o.ts,
                 rank() OVER (PARTITION BY o.event_id, o.market_id, o.bookmaker_id ORDER BY o.ts DESC) AS n
          FROM odds_snapshot o JOIN d ON d.event_id = o.event_id
          JOIN market m ON m.id = o.market_id JOIN bookmaker b ON b.id = o.bookmaker_id
          WHERE o.source = %s AND NOT o.is_closing AND o.ts <= d.polled_at AND b.code = ANY(%s)
        )
        SELECT event_id, market, line::float, book, selection, price::float, ts FROM q WHERE n = 1
        """,
        (ids, [polls[i][0] for i in ids], PROVIDER, books),
    ).fetchall()
    out: dict = {}
    for ev, market, line, book, sel, price, ts in rows:
        if line_key(book, market, line) in polls[ev][1]:
            out.setdefault((ev, market, line), []).append(Quote(sel, price, ts, book))
    return out


def _source_line(conn, ev: int, polled_at: datetime, keys: set[str], quotes: dict, source: str, derived: str):
    """Pinnacle's own goals line in that poll: (line, quotes), or None."""
    if line_key(source, "OU", TESTED_LINE) in keys:
        qs = [q for q in quotes.get((ev, "OU", TESTED_LINE), []) if q.bookmaker == source]
        return (TESTED_LINE, qs) if qs else None
    if line_key(derived, "OU", TESTED_LINE) not in keys:
        return None
    r = conn.execute(
        """
        SELECT d.source_line::float, d.source_over::float, d.source_under::float, d.ts
        FROM odds_derivation d JOIN bookmaker b ON b.id = d.bookmaker_id
        WHERE d.event_id = %s AND b.code = %s AND NOT d.is_closing AND d.ts <= %s ORDER BY d.ts DESC LIMIT 1
        """,
        (ev, derived, polled_at),
    ).fetchone()
    return r and (r[0], [Quote("over", r[1], r[3], source), Quote("under", r[2], r[3], source)])


def _combos(conn, config: Config, mv: MatchView, keys: set[str], quotes: dict, rho: float) -> None:
    s = config.settings
    pair = config_for(config)
    found = pair and _source_line(conn, mv.event_id, mv.polled_at, keys, quotes, *pair)
    if not found:
        mv.no_combos = "Pinnacle had no goals line in the last poll"
        return
    line, totals = found
    result = [q for q in quotes.get((mv.event_id, "1X2", None), []) if q.bookmaker == pair[0]]
    try:
        a = devig(Snapshot.validate("1X2", result), s.edge.devig_method)
        b = devig(Snapshot.validate("OU", totals), s.edge.devig_method)
        if a.status != "ok" or b.status != "ok":
            raise NoFit("unusable Pinnacle prices")
        start = G.plain(a.probs, line, b.probs["over"], rho)
        grid = G.project(start.matrix, a.probs, line, b.probs["over"])
    except (IncompleteMarket, NoFit) as e:
        mv.no_combos = f"no score grid: {e}"
        return
    mv.source_line, mv.max_gap = line, grid.max_gap
    if grid.max_gap > s.line_lab.combo_max_gap:
        mv.no_combos = "the score grid does not match Pinnacle closely enough"
        return
    # Passed the test in docs/line-lab-test.md: line 2.5, home and away only.
    mv.combos = [
        ComboView(c, c.min_price(s.line_lab.combo_margin), line != TESTED_LINE or c.result == "draw")
        for c in C.combos(grid.matrix)
    ]


def next_polls(conn, config: Config, events: list[tuple], now: datetime) -> list[tuple[datetime, str, str]]:
    s = config.settings.odds_api
    sport = {c: config.competition(c).provider_code(PROVIDER) for c in s.competitions}
    back = {v: k for k, v in sport.items()}
    fx: dict[str, list[Fixture]] = {}
    for ev, _, comp, ko in events:
        fx.setdefault(sport[comp], []).append(Fixture(str(ev), ko))
    horizon = now + timedelta(hours=config.settings.line_lab.horizon_hours)
    seen: dict[str, tuple] = {}
    start = now - timedelta(minutes=now.minute % s.tick_minutes, seconds=now.second, microseconds=now.microsecond)
    for t, sp, kind in simulate(fx, start, horizon, s, last_polls(conn, list(back))):
        seen.setdefault(sp, (t, back[sp], kind))
    return sorted(seen.values())


def _eligible(typed, meta: dict[int, MatchView], config: Config) -> dict[str, tuple[MatchView, ComboView, float]]:
    """Typed prices that may compete with a single: usable odds, a tested combo, at or above its minimum price."""
    s = config.settings.edge
    out = {}
    for i, t in enumerate(typed):
        mv = meta.get(t.event_id)
        if mv is None or mv.freshness not in ("fresh", "ageing"):
            continue
        for v in mv.combos:
            same = (v.combo.family, v.combo.result, v.combo.other) == (t.family, t.result, t.other)
            if same and not v.experimental and v.min_price <= t.price <= s.acca_max_combined_odds:
                out[f"c{i}"] = (mv, v, t.price)
    return out


def build(conn: psycopg.Connection, config: Config, now: datetime, typed: Sequence[TypedPrice] = ()) -> Lines:
    st = config.settings
    s = st.edge
    comps = st.odds_api.competitions
    events = _events(conn, comps, now, now + timedelta(hours=st.line_lab.horizon_hours))
    polls = _polls(conn, [e[0] for e in events], now)
    quotes = _quotes(conn, polls, s.live_quote_books())
    rho = {c: latest_rho(conn, c, st.odds_api.derived_rho_default) for c in {e[2] for e in events}}

    matches, infos, meta = [], [], {}
    for ev, label, comp, ko in events:
        polled = polls[ev][0] if ev in polls else None
        mv = MatchView(ev, label, comp, ko, polled, freshness(polled, now, config))
        if polled is None:
            mv.no_combos = "no odds yet"
        else:
            _combos(conn, config, mv, polls[ev][1], quotes, rho[comp])
            if mv.freshness in ("fresh", "ageing"):
                infos.append(EventInfo(ev, ko, polled, ko.astimezone(LONDON).date().isoformat(), label))
        matches.append(mv)
        meta[ev] = mv

    usable = {i.event_id for i in infos}
    exchanges = {b.code for b in config.bookmakers.values() if b.kind == "exchange"}
    cands, _ = evaluate(
        infos, [], {k: v for k, v in quotes.items() if k[0] in usable}, s, exchanges, require_model=False
    )
    picks = select(cands, s, prob_of=lambda c: c.p_ref, keep=lambda c: c.bookmaker != c.ref_book)
    singles = {f"s{i}": p for i, p in enumerate(picks)}
    combos = _eligible(typed, meta, config)
    opened = open_by_event(conn, st.tracker.bankroll)

    # A match is the single, a combo or nothing. They are compared on cautious chances; with no combo
    # to compare, the single stands under today's rules.
    contested = {mv.event_id for mv, _, _ in combos.values()}
    options = [
        Bet(k, p.candidate.event_id, p.candidate.p_ref_conservative or p.p, p.candidate.effective_price)
        for k, p in singles.items()
        if p.candidate.event_id in contested
    ] + [Bet(k, mv.event_id, 1 / v.min_price, price) for k, (mv, v, price) in combos.items()]
    won = {b.event_id: b.key for b in choose(options, s, opened)}
    with_single = {p.candidate.event_id for p in singles.values()}
    beaten = {ev for ev, key in won.items() if key in combos}
    singles = {k: p for k, p in singles.items() if p.candidate.event_id not in beaten}
    combos = {k: c for k, c in combos.items() if won.get(c[0].event_id) == k}

    def slate(mv: MatchView) -> str:
        return mv.starts_at.astimezone(LONDON).date().isoformat()

    sized = size(
        [
            (k, p.candidate.event_id, p.candidate.slate, full_kelly(binary_outcome(p.p), p.candidate.effective_price))
            for k, p in singles.items()
        ]
        + [
            (k, mv.event_id, slate(mv), full_kelly(binary_outcome(1 / v.min_price), price))
            for k, (mv, v, price) in combos.items()
        ],
        s.kelly_fraction, s.max_stake_pct, s.max_match_exposure_pct, s.max_slate_exposure_pct,
        open_exposure_pct(conn, st.tracker.bankroll), opened,
    )  # fmt: skip
    stakes: dict[str, tuple[Stake, float]] = {}
    for k in sized:
        amount = round_down(k.stake, st.tracker.bankroll, st.tracker.stake_round_to)
        stakes[k.key] = (replace(k, stake=amount / st.tracker.bankroll), amount)

    out = [
        Suggestion(p.candidate, meta[p.candidate.event_id].competition, meta[p.candidate.event_id].polled_at,
                   meta[p.candidate.event_id].freshness, *stakes[k])
        for k, p in singles.items()
    ]  # fmt: skip
    combo_out = [
        ComboPick(mv, v, price, *stakes[k], mv.event_id in with_single) for k, (mv, v, price) in combos.items()
    ]
    out.sort(key=lambda x: (x.candidate.starts_at, -x.candidate.ev_vs_ref))
    return Lines(now, out, combo_out, matches, next_polls(conn, config, events, now))
