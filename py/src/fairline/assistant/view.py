"""What the AI accas page shows: upcoming gameweeks with notes, runs and picks, Line Lab singles, and the record."""

from __future__ import annotations

from datetime import datetime

import psycopg

from fairline.assistant import data as D
from fairline.assistant import files as F
from fairline.assistant import run as R
from fairline.assistant import spend as M
from fairline.core.config import Config
from fairline.edge import lines as L

PER_COMPETITION = 2  # upcoming gameweeks shown for each competition


def status(conn: psycopg.Connection, config: Config, now: datetime) -> dict:
    a = config.settings.assistant
    why = M.reason(conn, config)
    used = M.spent(conn, now) if M.ready(conn) else 0.0
    if why is None and used >= a.monthly_cap_usd:
        why = "This month's spending cap is used up."
    return {"available": why is None, "reason": why, "model": a.model, "spent_usd": used, "cap_usd": a.monthly_cap_usd}


def _runs(conn, competition: str, key: str) -> list[dict]:
    runs = conn.execute(
        """
        SELECT id, ran_at, trigger, status, problem, cost_usd::float, files_used, kinds FROM assistant_run
        WHERE competition = %s AND gameweek = %s ORDER BY ran_at DESC, id DESC LIMIT 12
        """,
        (competition, key),
    ).fetchall()
    out = []
    for i, ran_at, trigger, st, problem, cost, files_used, kinds in runs:
        picks = conn.execute(
            """
            SELECT kind, summary, bookmaker, price, ai_chance, sharp_chance, legs, result, settled_price
            FROM assistant_pick WHERE run_id = %s ORDER BY kind
            """,
            (i,),
        ).fetchall()
        out.append({
            "id": i, "ran_at": ran_at, "trigger": trigger, "status": st, "problem": problem, "cost_usd": cost,
            "files_used": [f["name"] for f in files_used], "kinds": kinds,
            "picks": [
                dict(zip(("kind", "summary", "bookmaker", "price", "ai_chance", "sharp_chance", "legs", "result",
                          "settled_price"), p, strict=True))
                for p in picks
            ],
        })  # fmt: skip
    return out


def record(conn: psycopg.Connection) -> list[dict]:
    """Settled suggestions by kind: how often they won against what the AI and Pinnacle expected, and the
    profit from a 1-unit stake on each."""
    rows = conn.execute(
        """
        SELECT kind, count(*), count(*) FILTER (WHERE result = 'won'),
               avg(ai_chance), avg(sharp_chance),
               sum(CASE WHEN result = 'won' THEN settled_price - 1 WHEN result = 'lost' THEN -1 ELSE 0 END)
        FROM assistant_pick WHERE result IN ('won', 'lost') AND price IS NOT NULL GROUP BY kind ORDER BY kind
        """
    ).fetchall()
    return [
        {"kind": k, "settled": n, "won": w, "ai_expected": float(a), "sharp_expected": float(s), "profit": float(p)}
        for k, n, w, a, s, p in rows
    ]


def page(conn: psycopg.Connection, config: Config, now: datetime) -> dict:
    gws, seen = [], {}
    for gw in D.gameweeks(conn, config, now):
        if seen.get(gw.competition, 0) >= PER_COMPETITION:
            continue
        seen[gw.competition] = seen.get(gw.competition, 0) + 1
        gws.append(gw)
    lines = L.build(conn, config, now)
    singles: dict[int, list] = {}
    for s in lines.suggestions:
        singles.setdefault(s.candidate.event_id, []).append(s)
    notes = {
        (c, k): (b, t)
        for c, k, b, t in conn.execute("SELECT competition, gameweek, body, updated_at FROM assistant_note")
    }
    out = []
    for gw in gws:
        body, updated = notes.get((gw.competition, gw.key), ("", None))
        options = D.legs(conn, config, gw, now)
        labels = {lg.event_id: (lg.label, lg.kickoff) for lg in options}
        close = [
            {"event_id": ev, "match": labels[ev][0], "kickoff": labels[ev][1], **p}
            for ev, p in R.close_matches(options, config.settings.assistant.close_draw).items()
        ]
        out.append({
            "competition": gw.competition, "gameweek": gw.key, "round": gw.round, "first_kickoff": gw.first_kickoff,
            "run_at": gw.run_at(config), "matches": len(gw.matches), "notes": body, "notes_updated_at": updated,
            "files": F.listing(conn, gw.competition, gw.key), "close_matches": close,
            "runs": _runs(conn, gw.competition, gw.key),
            "singles": [
                {"event_id": s.candidate.event_id, "match": s.candidate.label, "kickoff": s.candidate.starts_at,
                 "market": s.candidate.market, "line": s.candidate.line, "selection": s.candidate.selection,
                 "bookmaker": s.candidate.bookmaker, "price": s.candidate.price, "sharp_chance": s.candidate.p_ref,
                 "value": s.candidate.ev_vs_ref, "stake_amount": s.amount, "stake_pct": s.stake.stake,
                 "polled_at": s.polled_at}
                for m in gw.matches for s in singles.get(m.event_id, [])
            ],
        })  # fmt: skip
    return {"status": status(conn, config, now), "gameweeks": out, "record": record(conn),
            "big_min_legs": config.settings.assistant.big_min_legs,
            "notes_max_chars": config.settings.assistant.notes_max_chars,
            "files_max_chars": config.settings.assistant.files_max_chars, "files": F.listing(conn),
            "close_draw": config.settings.assistant.close_draw}  # fmt: skip
