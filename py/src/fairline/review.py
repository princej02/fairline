"""P3.4 monthly review: one calendar month (UTC, as the credit budget) on one page.

Sections: your real bets, paper suggestions, AI accas, odds credits and AI spend, and where each evidence
test stands. Each section says in plain words what its numbers can and cannot show yet: a month is
usually far too few bets to tell skill from luck, so the wording leans on sample size.

Bets and paper picks belong to the month they were placed or saved in; AI accas to the month of their run.
Test bets are left out everywhere.
"""

from __future__ import annotations

import calendar
from datetime import UTC, datetime

import psycopg

from fairline.core.config import Config
from fairline.ingest.the_odds_api.resolve import PROVIDER
from fairline.tracker import evidence as E

ENOUGH_CLV = 50  # bets with a close before an average CLV starts to mean much
ENOUGH_PROFIT = 300  # settled bets before profit says much about skill


def bounds(month: str) -> tuple[datetime, datetime]:
    """'2026-12' -> [1 Dec 00:00 UTC, 1 Jan 00:00 UTC)."""
    y, m = (int(x) for x in month.split("-"))
    start = datetime(y, m, 1, tzinfo=UTC)
    return start, datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=UTC)


def months(conn: psycopg.Connection, now: datetime) -> list[str]:
    """Months with anything to review, newest first; always includes this month."""
    rows = conn.execute(
        """
        SELECT DISTINCT to_char(t AT TIME ZONE 'UTC', 'YYYY-MM') FROM (
          SELECT placed_at AS t FROM tracked_bet WHERE NOT is_test
          UNION ALL SELECT saved_at FROM paper_pick
          UNION ALL SELECT ran_at FROM assistant_run
          UNION ALL SELECT started_at FROM ingestion_run WHERE source = %s AND stats ? 'credits'
        ) x
        """,
        (PROVIDER,),
    ).fetchall()
    out = {r[0] for r in rows} | {now.astimezone(UTC).strftime("%Y-%m")}
    return sorted(out, reverse=True)


def _clv_words(n: int, avg: float | None) -> str:
    if n == 0:
        return "No closing prices yet, so nothing to say about CLV."
    sign = "beat" if (avg or 0) > 0 else "trailed"
    if n < ENOUGH_CLV:
        return (f"{n} with a closing price. On average they {sign} the close, but under {ENOUGH_CLV} bets an "
                "average CLV moves a lot from week to week; treat it as a first look, not a verdict.")  # fmt: skip
    return f"{n} with a closing price, enough for the average CLV to start meaning something: they {sign} the close."


def _profit_words(settled: int) -> str:
    if settled == 0:
        return "Nothing settled yet."
    return (f"{settled} settled. Profit this small a sample is mostly luck: even a real 3% edge needs several hundred "
            f"bets (about {ENOUGH_PROFIT}+) before profit reliably shows it. CLV is the quicker test.")  # fmt: skip


def bets(conn: psycopg.Connection, start: datetime, end: datetime) -> dict:
    """Your real bets placed this month (test bets left out). CLV is like-for-like market CLV for singles and
    accas; Bet Builders have their own estimated CLV, kept apart as everywhere else."""
    rows = conn.execute(
        """
        SELECT b.id, coalesce(b.strategy, 'manual'), b.status, b.stake::float, b.pnl::float, b.combo_family IS NOT NULL,
               b.combo_clv,
               CASE WHEN b.combo_family IS NULL AND bool_and(l.close_fair_prob IS NOT NULL OR l.result = 'void')
                         AND bool_or(l.result IS DISTINCT FROM 'void')
                    THEN exp(sum(ln(l.effective_price::float * l.close_fair_prob))
                             FILTER (WHERE l.result IS DISTINCT FROM 'void')) - 1 END
        FROM tracked_bet b JOIN tracked_bet_leg l ON l.bet_id = b.id
        WHERE NOT b.is_test AND b.placed_at >= %s AND b.placed_at < %s
        GROUP BY b.id
        """,
        (start, end),
    ).fetchall()
    by: dict[str, dict] = {}
    for _, strategy, status, stake, pnl, combo, combo_clv, clv in rows:
        s = by.setdefault(strategy, {"strategy": strategy, "bets": 0, "open": 0, "won": 0, "lost": 0, "void": 0,
                                     "staked": 0.0, "pnl": 0.0, "clv": [], "estimated": combo})  # fmt: skip
        s["bets"] += 1
        s[status if status in ("open", "won", "lost", "void") else "open"] += 1
        if status in ("won", "lost"):
            s["staked"] += stake
            s["pnl"] += pnl or 0.0
        c = combo_clv if combo else clv
        if c is not None and status != "void":
            s["clv"].append(c)
    out = []
    for s in sorted(by.values(), key=lambda x: -x["bets"]):
        clv = s.pop("clv")
        settled = s["won"] + s["lost"]
        s |= {"settled": settled, "roi": s["pnl"] / s["staked"] if s["staked"] else None,
              "with_clv": len(clv), "avg_clv": sum(clv) / len(clv) if clv else None,
              "beat_close": sum(c > 0 for c in clv) / len(clv) if clv else None}  # fmt: skip
        out.append(s)
    total_clv = [s for s in out if not s["estimated"]]
    n = sum(s["with_clv"] for s in total_clv)
    avg = sum((s["avg_clv"] or 0) * s["with_clv"] for s in total_clv) / n if n else None
    settled = sum(s["settled"] for s in out)
    words = [_clv_words(n, avg), _profit_words(settled)] if out else ["No real bets logged this month."]
    if any(s["estimated"] for s in out):
        words.append(
            "Bet Builder CLV is an estimate from a score grid, not a market price, so it is shown on its own line."
        )
    return {"by_strategy": out, "words": words}


def paper(conn: psycopg.Connection, start: datetime, end: datetime) -> dict:
    r = conn.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE result IN ('won', 'lost')), count(*) FILTER (WHERE result = 'won'),
               avg(clv) FILTER (WHERE result IS DISTINCT FROM 'void'),
               count(clv) FILTER (WHERE result IS DISTINCT FROM 'void'),
               avg((clv > 0)::int) FILTER (WHERE clv IS NOT NULL AND result IS DISTINCT FROM 'void'),
               coalesce(sum(CASE WHEN result = 'won' THEN effective_price - 1 WHEN result = 'lost' THEN -1 END), 0)
        FROM paper_pick WHERE saved_at >= %s AND saved_at < %s
        """,
        (start, end),
    ).fetchone()
    saved, settled, won, avg, n, beat, profit = r
    words = (["No Line Lab suggestions were saved this month."] if not saved else
             [_clv_words(n, avg), _profit_words(settled),
              "Paper prices may not have been there for long or for much; your real bets are the true test."])  # fmt: skip
    return {"saved": saved, "settled": settled, "won": won, "avg_clv": avg, "with_clv": n, "beat_close": beat,
            "profit": float(profit), "words": words}  # fmt: skip


def ai(conn: psycopg.Connection, start: datetime, end: datetime) -> dict:
    runs, failed, cost = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE status = 'failed'), coalesce(sum(cost_usd), 0)::float "
        "FROM assistant_run WHERE ran_at >= %s AND ran_at < %s",
        (start, end),
    ).fetchone()
    kinds = []
    for kind, n, settled, won, ai_exp, sharp_exp, profit in conn.execute(
        """
        SELECT p.kind, count(*), count(p.result) FILTER (WHERE p.result IN ('won', 'lost')),
               count(*) FILTER (WHERE p.result = 'won'),
               coalesce(sum(p.ai_chance) FILTER (WHERE p.result IN ('won', 'lost')), 0),
               coalesce(sum(p.sharp_chance) FILTER (WHERE p.result IN ('won', 'lost')), 0),
               coalesce(sum(CASE WHEN p.result = 'won' AND p.settled_price IS NOT NULL THEN p.settled_price - 1
                                 WHEN p.result = 'lost' THEN -1 END), 0)
        FROM assistant_pick p JOIN assistant_run r ON r.id = p.run_id
        WHERE r.ran_at >= %s AND r.ran_at < %s GROUP BY p.kind ORDER BY p.kind
        """,
        (start, end),
    ):
        kinds.append({"kind": kind, "suggested": n, "settled": settled, "won": won, "ai_expected": float(ai_exp),
                      "sharp_expected": float(sharp_exp), "profit": float(profit)})  # fmt: skip
    words = []
    if not runs:
        words.append("The AI did not run this month.")
    for k in kinds:
        if k["settled"]:
            why = ("Long accas win rarely by design, so a month of them says very little"
                   if k["kind"] == "big" else "A few short accas are still far too few to judge")  # fmt: skip
            words.append(
                f"{'Big' if k['kind'] == 'big' else 'Short'} accas: {k['won']} won of {k['settled']}; the AI expected "
                f"{k['ai_expected']:.1f}, Pinnacle {k['sharp_expected']:.1f}. {why}. If, over months, the AI keeps "
                "expecting more wins than Pinnacle and than actually happen, its chances run high."
            )
    return {"runs": runs, "failed": failed, "cost_usd": cost, "by_kind": kinds, "words": words}


def credits(conn: psycopg.Connection, config: Config, start: datetime, end: datetime) -> dict:
    rows = conn.execute(
        """
        SELECT coalesce(stats->>'kind', 'other'), count(*), coalesce(sum((stats->>'credits')::int), 0)
        FROM ingestion_run WHERE source = %s AND stats ? 'credits' AND started_at >= %s AND started_at < %s
        GROUP BY 1 ORDER BY 1
        """,
        (PROVIDER, start, end),
    ).fetchall()
    s = config.settings.odds_api
    by = [{"kind": k, "checks": n, "credits": int(c)} for k, n, c in rows]
    used = sum(x["credits"] for x in by)
    ai_spent = conn.execute(
        "SELECT coalesce(sum(cost_usd), 0)::float FROM study_call WHERE called_at >= %s AND called_at < %s",
        (start, end),
    ).fetchone()[0]
    a = config.settings.assistant
    return {"odds_used": used, "odds_budget": s.monthly_credit_budget, "by_kind": by,
            "extra_budget": s.extra_monthly_credits,
            "ai_spent_usd": ai_spent, "ai_cap_usd": a.monthly_cap_usd}  # fmt: skip


def evidence(conn: psycopg.Connection, config: Config, now: datetime) -> dict:
    """Where each evidence test stands now (they run over all time, not one month)."""
    tests = []
    for t in E.evidence(conn, config, now):
        if t.bets == 0 and t.waiting == 0:
            continue
        verdict = ("reached 20: strong evidence of an edge" if t.reached_on
                   else "no evidence yet" if t.peak < 2 else "some evidence, not enough")  # fmt: skip
        tests.append({"strategy": t.strategy, "kind": t.kind, "e": t.e, "peak": t.peak, "bets": t.bets,
                      "slates": t.slates, "verdict": verdict})  # fmt: skip
    return {"tests": tests, "threshold": E.THRESHOLD,
            "words": ["These scores cover all bets so far, not just this month, and are safe to check any time. "
                      "A score near 1 means no evidence either way yet; it is not a sign of losing."]}  # fmt: skip


def review(conn: psycopg.Connection, config: Config, month: str, now: datetime) -> dict:
    start, end = bounds(month)
    days = calendar.monthrange(start.year, start.month)[1]
    elapsed = min(1.0, max(0.0, (now - start).total_seconds() / (days * 86400)))
    return {
        "month": month, "start": start, "end": end, "complete": now >= end, "elapsed": elapsed,
        "bets": bets(conn, start, end), "paper": paper(conn, start, end), "ai": ai(conn, start, end),
        "costs": credits(conn, config, start, end), "evidence": evidence(conn, config, now),
    }  # fmt: skip


__all__ = ["bounds", "months", "review"]
