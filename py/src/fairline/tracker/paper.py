"""Paper suggestions: every Line Lab suggestion, saved once and scored like a real bet, without betting.

- Saved by a job every 5 minutes, so a suggestion is caught while its price is under 30 minutes old.
- One per match per rule set: the first suggestion seen. A saved row is never changed except to add
  its close and result, so a later, better price cannot improve the record.
- Scored with the tracker's own rules: a like-for-like sharp close (quoted against quoted, derived
  from the same line against derived), and void when the match is cancelled or moved too far.
- Evidence: each pick is a 1-unit bet in the e-process, as strategy "paper", apart from your bets.

Caveat: a paper price may not have been there to bet, or only for a small stake. Real bets stay the test.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

import psycopg

from fairline.core.config import Config
from fairline.edge import lines as L
from fairline.tracker.evidence import EvBet, rules_fingerprint
from fairline.tracker.service import Ref, leg_result, reference_at

STRATEGY = "paper"


def capture(conn: psycopg.Connection, config: Config, now: datetime) -> int:
    """Save each current suggestion not saved yet. Returns how many were new."""
    rules = rules_fingerprint(config.settings.edge)
    n = 0
    for s in L.build(conn, config, now).suggestions:
        c = s.candidate
        if c.starts_at <= now:
            continue
        ref = reference_at(conn, config, c.event_id, c.market, c.line, s.polled_at, closing=False)
        if ref is None or c.selection not in ref.probs:
            continue
        row = conn.execute(
            """
            INSERT INTO paper_pick (saved_at, rules, event_id, kickoff_at, market, line, selection, bookmaker, price,
              effective_price, polled_at, ref_book, ref_fair_prob, ref_odds_ts, ref_source_line)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (event_id, rules) DO NOTHING RETURNING id
            """,
            (now, rules, c.event_id, c.starts_at, c.market, c.line, c.selection, c.bookmaker, c.price,
             c.effective_price, s.polled_at, ref.book, ref.probs[c.selection], ref.ts, ref.source_line),
        ).fetchone()  # fmt: skip
        n += row is not None
    conn.commit()
    return n


def score(conn: psycopg.Connection, config: Config, now: datetime) -> dict[str, int]:
    """Add the like-for-like close and the result where they are known. Free and safe to repeat."""
    void_after = timedelta(hours=config.settings.tracker.postponed_void_hours)
    rows = conn.execute(
        """
        SELECT p.id, p.event_id, p.market, p.line, p.selection, p.effective_price, p.close_fair_prob, p.result,
               p.ref_book, p.ref_odds_ts, p.ref_source_line, e.status, e.starts_at, p.kickoff_at,
               r.home_goals, r.away_goals
        FROM paper_pick p JOIN event e ON e.id = p.event_id LEFT JOIN football_result r ON r.event_id = e.id
        WHERE p.result IS NULL OR (p.close_fair_prob IS NULL AND p.clv_note IS NULL)
        """
    ).fetchall()
    n_close = n_result = 0
    for pid, ev, market, line, sel, eff, close_p, result, rbook, rts, rsrc, status, ko, ko0, hg, ag in rows:
        if close_p is None and now >= ko0:
            like = Ref(rbook, {}, rts, rsrc)
            ref = reference_at(conn, config, ev, market, line, datetime.max, closing=True, like=like)
            if ref and sel in ref.probs:
                p = ref.probs[sel]
                conn.execute(
                    "UPDATE paper_pick SET close_book = %s, close_fair_prob = %s, close_source_line = %s, clv = %s "
                    "WHERE id = %s",
                    (ref.book, p, ref.source_line, eff * p - 1, pid),
                )
                n_close += 1
            elif other := reference_at(conn, config, ev, market, line, datetime.max, True):
                have = f"derived from {other.source_line:g}" if other.derived else "quoted"
                want = f"derived from {rsrc:g}" if rsrc is not None else "quoted"
                conn.execute(
                    "UPDATE paper_pick SET clv_note = %s WHERE id = %s",
                    (f"no like-for-like close: saved against {want}, close is {have}", pid),
                )
        if result is None:
            r = leg_result(market, sel, line, status, ko, ko0, hg, ag, now, void_after)
            if r:
                conn.execute("UPDATE paper_pick SET result = %s, settled_at = %s WHERE id = %s", (r, now, pid))
                n_result += 1
    conn.commit()
    return {"closes": n_close, "results": n_result}


def bets(conn: psycopg.Connection, config: Config, now: datetime) -> list[EvBet]:
    """Paper picks as 1-unit bets for the evidence tests."""
    grace = timedelta(hours=config.settings.tracker.postponed_void_hours)
    out = []
    for pid, rules, ev, ko, saved, eff, close_p, note, result in conn.execute(
        """
        SELECT id, rules, event_id, kickoff_at, saved_at, effective_price, close_fair_prob, clv_note, result
        FROM paper_pick ORDER BY id
        """
    ):
        status = "open" if result is None else result
        out.append(
            EvBet(
                id=-pid,  # never collides with a real bet id
                key=(STRATEGY, rules),
                events=frozenset([ev]),
                first_kickoff=ko,
                last_kickoff=ko,
                logged_at=saved,
                status=status,
                is_test=False,
                void_by_hand=False,
                profit=None if result is None else (eff if result == "won" else 0.0 if result == "lost" else None),
                clv=None if close_p is None else eff * close_p,
                clv_missing=close_p is None and (note is not None or now > ko + grace),
            )
        )
    return out


def summary(conn: psycopg.Connection, limit: int = 30) -> dict:
    """Totals and the latest picks, for the tracker page."""
    tot = conn.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE result IN ('won', 'lost')), count(*) FILTER (WHERE result = 'won'),
               avg(clv) FILTER (WHERE result <> 'void' OR result IS NULL),
               count(clv) FILTER (WHERE result <> 'void' OR result IS NULL),
               avg((clv > 0)::int) FILTER (WHERE clv IS NOT NULL AND (result <> 'void' OR result IS NULL)),
               sum(CASE WHEN result = 'won' THEN effective_price - 1 WHEN result = 'lost' THEN -1 ELSE 0 END),
               min(saved_at)
        FROM paper_pick
        """
    ).fetchone()
    picks = conn.execute(
        """
        SELECT p.id, p.saved_at, p.event_id, h.name || ' v ' || a.name, p.kickoff_at, p.market, p.line, p.selection,
               p.bookmaker, p.price, p.ref_fair_prob, p.effective_price * p.ref_fair_prob - 1, p.clv, p.clv_note, p.result
        FROM paper_pick p JOIN event e ON e.id = p.event_id
        JOIN participant h ON h.id = e.home_id JOIN participant a ON a.id = e.away_id
        ORDER BY p.saved_at DESC, p.id DESC LIMIT %s
        """,
        (limit,),
    ).fetchall()
    keys = ("id", "saved_at", "event_id", "match", "kickoff", "market", "line", "selection", "bookmaker", "price",
            "sharp_chance", "value", "clv", "clv_note", "result")  # fmt: skip
    by_result: dict[str, int] = defaultdict(int)
    for p in picks:
        by_result[p[-1] or "open"] += 1
    return {
        "saved": tot[0], "settled": tot[1], "won": tot[2],
        "avg_clv": None if tot[3] is None else float(tot[3]), "with_clv": tot[4],
        "beat_close": None if tot[5] is None else float(tot[5]),
        "profit": float(tot[6] or 0.0), "since": tot[7],
        "picks": [dict(zip(keys, p, strict=True)) for p in picks],
    }  # fmt: skip
