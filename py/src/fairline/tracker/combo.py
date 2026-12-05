"""P3.3 combos in the tracker: a same-match Bet Builder logged as one ticket at the price you typed.

- Two legs on one match: a result (home, draw, away) and over/under 2.5 or both teams to score.
  The legs have no prices of their own; the ticket's price is the one the bookmaker offered.
- Its chance comes from the score grid Line Lab uses: fitted to Pinnacle's match odds and goals
  line (`kl_plain`, which passed docs/line-lab-test.md on closing prices). That is a model
  estimate, not a market price, so its CLV is labelled an estimate.
- Like-for-like: the close grid must be fitted to the same kind of goals line as the placement one
  (Pinnacle's own 2.5, or a derivation from the same line).
- Evidence: combos are their own strategy ("combo") and never enter the main CLV test.
- Settled from the score: won if both legs won, void if the match is void, otherwise lost.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import psycopg

from fairline.core.config import Config
from fairline.edge import combos as C
from fairline.edge.devig import IncompleteMarket, Quote, Snapshot, devig
from fairline.ingest.the_odds_api.derive import config_for, latest_rho
from fairline.models.football import market_grid as G
from fairline.models.football.implied import NoFit
from fairline.tracker.evidence import rules_fingerprint
from fairline.tracker.service import Ref, leg_result, reference_at

STRATEGY = "combo"
TESTED_LINE = 2.5
OTHER_LEG = {"result_ou": ("OU", TESTED_LINE), "result_btts": ("BTTS", None)}


@dataclass(frozen=True)
class Grid:
    matrix: np.ndarray  # home goals x away goals
    ts: datetime
    source_line: float
    derived: bool


@dataclass(frozen=True)
class GridRef:
    p: float  # the combo's chance
    ts: datetime
    source_line: float  # Pinnacle's goals line the grid was fitted to
    derived: bool  # the 2.5 price was derived from another line


def grid_at(
    conn: psycopg.Connection,
    config: Config,
    event_id: int,
    at: datetime,
    closing: bool,
    like: GridRef | None = None,
) -> Grid | str:
    """The score grid fitted to Pinnacle's prices at `at` (or at the close), or why there is none."""
    pair = config_for(config)
    if pair is None:
        return "no sharp book configured"
    source, derived = pair
    r1 = reference_at(conn, config, event_id, "1X2", None, at, closing)
    if r1 is None or r1.book != source:
        return "Pinnacle had no match odds"
    like_ou = (
        None
        if like is None
        else Ref(derived if like.derived else source, {}, like.ts, like.source_line if like.derived else None)
    )
    ou = reference_at(conn, config, event_id, "OU", TESTED_LINE, at, closing, like=like_ou)
    if ou is None:
        return "no like-for-like goals line at the close" if like else "Pinnacle had no goals line"
    if ou.derived:  # fit to the line Pinnacle actually quoted, as Line Lab does
        row = conn.execute(
            "SELECT d.source_over::float, d.source_under::float FROM odds_derivation d JOIN bookmaker b ON b.id = d.bookmaker_id "
            "WHERE d.event_id = %s AND b.code = %s AND d.is_closing = %s AND d.ts = %s",
            (event_id, ou.book, closing, ou.ts),
        ).fetchone()
        if row is None:
            return "the derived goals line has no source prices"
        totals = [Quote("over", row[0], ou.ts, source), Quote("under", row[1], ou.ts, source)]
        line = ou.source_line
    else:
        totals, line = None, TESTED_LINE
    comp = conn.execute(
        "SELECT c.code FROM event e JOIN season s ON s.id = e.season_id JOIN competition c ON c.id = s.competition_id "
        "WHERE e.id = %s",
        (event_id,),
    ).fetchone()[0]
    rho = latest_rho(conn, comp, config.settings.odds_api.derived_rho_default)
    try:
        over = ou.probs["over"]
        if totals is not None:
            fit = devig(Snapshot.validate("OU", totals), config.settings.edge.devig_method)
            if fit.status != "ok":
                raise NoFit("unusable goals line prices")
            over = fit.probs["over"]
        grid = G.project(G.plain(r1.probs, line, over, rho).matrix, r1.probs, line, over)
    except (IncompleteMarket, NoFit) as e:
        return f"no score grid: {e}"
    if grid.max_gap > config.settings.line_lab.combo_max_gap:
        return "the score grid does not match Pinnacle closely enough"
    return Grid(grid.matrix, max(r1.ts, ou.ts), line, ou.derived)


def grid_ref(
    conn: psycopg.Connection,
    config: Config,
    event_id: int,
    family: str,
    result: str,
    other: str,
    at: datetime,
    closing: bool,
    like: GridRef | None = None,
) -> GridRef | str:
    """The combo's chance from Pinnacle's prices at `at` (or at the close), or why there is none."""
    g = grid_at(conn, config, event_id, at, closing, like)
    if isinstance(g, str):
        return g
    p = next((c.p for c in C.combos(g.matrix) if (c.family, c.result, c.other) == (family, result, other)), None)
    if p is None:
        return "unknown combo"
    return GridRef(p, g.ts, g.source_line, g.derived)


def experimental(result: str, source_line: float) -> bool:
    """As Line Lab: draw combos, and grids fitted to a line other than 2.5, were not shown to be reliable."""
    return result == "draw" or source_line != TESTED_LINE


def log_combo(
    conn: psycopg.Connection,
    config: Config,
    event_id: int,
    family: str,
    result: str,
    other: str,
    price: float,
    bookmaker: str,
    stake: float,
    placed_at: datetime,
    notes: str | None = None,
    is_test: bool = False,
) -> int:
    if family not in OTHER_LEG or result not in C.RESULTS or (family, result, other) not in C.masks(2):
        raise ValueError(f"unknown combo {family} {result} {other}")
    if bookmaker not in config.settings.edge.bettable_books or config.bookmakers[bookmaker].kind != "book":
        raise ValueError(f"{bookmaker} is not one of your bookmakers (exchanges have no Bet Builders)")
    if price <= 1:
        raise ValueError("price must be above 1")
    ko = conn.execute("SELECT starts_at FROM event WHERE id = %s", (event_id,)).fetchone()
    if ko is None:
        raise ValueError(f"unknown event {event_id}")
    if placed_at >= ko[0]:
        raise ValueError(f"event {event_id} has already kicked off; only pre-match bets are tracked")
    ref = grid_ref(conn, config, event_id, family, result, other, placed_at, closing=False)
    p_ref, ref_ts, src, exp = (
        (None, None, None, result == "draw")
        if isinstance(ref, str)
        else (ref.p, ref.ts, ref.source_line, experimental(result, ref.source_line))
    )
    market, line = OTHER_LEG[family]
    with conn.transaction():
        book_id = conn.execute("SELECT id FROM bookmaker WHERE code = %s", (bookmaker,)).fetchone()[0]
        bet_id = conn.execute(
            """
            INSERT INTO tracked_bet (placed_at, bookmaker_id, stake, price, status, notes, strategy, source, bankroll,
              is_test, rules, combo_family, combo_experimental, combo_p_ref, combo_ref_ts, combo_source_line, combo_clv_note)
            VALUES (%s, %s, %s, %s, 'open', %s, %s, 'manual', %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (placed_at, book_id, stake, price, notes, STRATEGY, config.settings.tracker.bankroll, is_test,
             rules_fingerprint(config.settings.edge), family, exp, p_ref, ref_ts, src,
             ref if isinstance(ref, str) else None),
        ).fetchone()[0]  # fmt: skip
        for n, (mkt, ln, sel) in enumerate([("1X2", None, result), (market, line, other)], 1):
            conn.execute(
                """
                INSERT INTO tracked_bet_leg (bet_id, leg_no, event_id, market_id, selection, bookmaker_id, kickoff_at)
                SELECT %s, %s, %s, m.id, %s, %s, %s FROM market m JOIN sport s ON s.id = m.sport_id
                WHERE s.code = 'football' AND m.code = %s AND m.line IS NOT DISTINCT FROM %s
                """,
                (bet_id, n, event_id, sel, book_id, ko[0], mkt, ln),
            )
    return bet_id


def refresh(conn: psycopg.Connection, config: Config, now: datetime) -> dict[str, int]:
    """Close estimate and settlement for combo tickets. Called inside the tracker's refresh transaction."""
    void_after = timedelta(hours=config.settings.tracker.postponed_void_hours)
    n_clv = n_settled = 0
    bets = conn.execute(
        """
        SELECT b.id, b.status, b.stake::float, b.price::float, b.combo_family, b.combo_p_ref, b.combo_ref_ts,
               b.combo_source_line::float, b.combo_close_p, b.combo_clv_note
        FROM tracked_bet b WHERE b.combo_family IS NOT NULL AND (b.status = 'open' OR b.combo_close_p IS NULL)
        """
    ).fetchall()
    for bid, status, stake, price, family, p_ref, ref_ts, src, close_p, note in bets:
        legs = conn.execute(
            """
            SELECT l.leg_no, l.event_id, m.code, m.line::float, l.selection, e.status, e.starts_at, l.kickoff_at,
                   r.home_goals, r.away_goals
            FROM tracked_bet_leg l JOIN market m ON m.id = l.market_id JOIN event e ON e.id = l.event_id
            LEFT JOIN football_result r ON r.event_id = e.id WHERE l.bet_id = %s ORDER BY l.leg_no
            """,
            (bid,),
        ).fetchall()
        ev, ko0 = legs[0][1], legs[0][7]
        result, other = legs[0][4], legs[1][4]
        if close_p is None and p_ref is not None and note is None and now >= ko0:
            like = GridRef(p_ref, ref_ts, src, src != TESTED_LINE)
            ref = grid_ref(conn, config, ev, family, result, other, datetime.max, closing=True, like=like)
            if isinstance(ref, GridRef):
                conn.execute(
                    "UPDATE tracked_bet SET combo_close_p = %s, combo_close_source_line = %s, combo_clv = %s WHERE id = %s",
                    (ref.p, ref.source_line, price * ref.p - 1, bid),
                )
                n_clv += 1
            elif now > ko0 + void_after or "like-for-like" in ref:
                conn.execute("UPDATE tracked_bet SET combo_clv_note = %s WHERE id = %s", (ref, bid))
        rs = []
        for _, _, mkt, ln, sel, est, ko, kk0, hg, ag in legs:
            r = leg_result(mkt, sel, ln, est, ko, kk0, hg, ag, now, void_after)
            rs.append(r)
        for (leg_no, *_), r in zip(legs, rs, strict=True):
            if r:
                conn.execute(
                    "UPDATE tracked_bet_leg SET result = %s WHERE bet_id = %s AND leg_no = %s", (r, bid, leg_no)
                )
        if status != "open" or None in rs:
            continue
        if "void" in rs:
            st, pnl = "void", 0.0
        elif all(r == "won" for r in rs):
            st, pnl = "won", stake * (price - 1)
        else:
            st, pnl = "lost", -stake
        conn.execute("UPDATE tracked_bet SET status = %s, pnl = %s, settled_at = now() WHERE id = %s", (st, pnl, bid))
        n_settled += 1
    return {"clv_filled": n_clv, "settled": n_settled}
