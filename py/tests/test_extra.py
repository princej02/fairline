"""P3.1 extra odds checks: the rule in docs/extra-checks-rule.md, its budget and its measure."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from fairline.core import db
from fairline.core.config import get_config
from fairline.ingest.football_data_co_uk.pipeline import ingest_season
from fairline.ingest.football_data_co_uk.source import Download
from fairline.ingest.the_odds_api import extra as X
from fairline.ingest.the_odds_api.poll import TickReport, _extra_checks, ledger, quoted_keys
from fairline.tracker import paper as P
from tests.dbreset import reset

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")]
FIX = Path(__file__).parent / "fixtures"
CFG = get_config()
KO = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
NOW = KO - timedelta(minutes=55)  # inside the extra window (T-60m .. T-20m)
EARLY = KO - timedelta(hours=2, minutes=15)  # the scheduled poll before it
M = timedelta(minutes=1)
EV = 900401
PIN = ("pinnacle", "1X2", None, {"home": 2.0, "draw": 3.5, "away": 4.0})  # fair home about 49%


def soft(home):
    return ("williamhill", "1X2", None, {"home": home, "draw": 3.3, "away": 3.6})


class Csv:
    def fetch(self, division, season, force=False):
        return Download((FIX / "E0_2425_sample.csv").read_bytes(), True, False, "fixture", None)


@pytest.fixture(scope="module")
def conn():
    reset(URL)
    c = psycopg.connect(URL)
    db.migrate(c)
    db.sync_reference(c, CFG)
    c.commit()
    ingest_season(c, "ENG1", "2024-25", source=Csv())
    season, home, away = c.execute("SELECT season_id, home_id, away_id FROM event LIMIT 1").fetchone()
    c.execute(
        "INSERT INTO event (id, season_id, starts_at, kickoff_time_known, home_id, away_id, status) "
        "OVERRIDING SYSTEM VALUE VALUES (%s, %s, %s, true, %s, %s, 'scheduled')",
        (EV, season, KO, home, away),
    )
    c.commit()
    yield c
    c.close()


@pytest.fixture(autouse=True)
def clean(conn):
    conn.rollback()
    for t in ("paper_pick", "odds_snapshot", "odds_derivation"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM ingestion_run WHERE source = 'the_odds_api'")
    conn.execute("UPDATE event SET status = 'scheduled', starts_at = %s WHERE id = %s", (KO, EV))
    conn.commit()


def poll(conn, at, *quotes, kind="window", credits=2):
    rows = []
    for book, market, line, prices in quotes:
        for sel, price in prices.items():
            rows.append({"event_id": EV, "bookmaker": book, "market": market, "line": line})
            conn.execute(
                "INSERT INTO odds_snapshot (ts, ts_estimated, event_id, market_id, bookmaker_id, selection, price, "
                "is_closing, source) SELECT %s, false, %s, m.id, b.id, %s, %s, false, 'the_odds_api' "
                "FROM market m, bookmaker b WHERE m.code = %s AND m.line IS NOT DISTINCT FROM %s AND b.code = %s "
                "ON CONFLICT DO NOTHING",
                (at - M, EV, sel, price, market, line, book),
            )
    stats = {"kind": kind, "credits": credits, "polled_at": at.isoformat(), "quoted": quoted_keys(rows)}
    conn.execute(
        "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES "
        "('the_odds_api', 'odds:soccer_epl', %s, 'ok', %s)",
        (at, json.dumps(stats)),
    )
    conn.commit()


def last(conn):
    return {"soccer_epl": conn.execute(
        "SELECT max((stats->>'polled_at')::timestamptz) FROM ingestion_run WHERE scope = 'odds:soccer_epl'"
    ).fetchone()[0]}  # fmt: skip


def with_odds(**kw):
    """CFG with [ingest.the_odds_api] values changed (settings.odds_api is read from there)."""
    ingest = CFG.settings.ingest | {"the_odds_api": CFG.settings.ingest["the_odds_api"] | kw}
    return CFG.model_copy(update={"settings": CFG.settings.model_copy(update={"ingest": ingest})})


def needs(conn, now=NOW, config=CFG):
    return X.plan(conn, config, now, last(conn))


def test_a_near_miss_gets_an_extra_check(conn):
    poll(conn, EARLY, PIN, soft(2.1))  # about +2.4%: under 3%, above 1.5%
    (n,) = needs(conn)
    assert (n.competition, n.sport) == ("ENG1", "soccer_epl") and n.why[EV] == pytest.approx(0.024, abs=0.01)


def test_no_extra_check_when_far_off_or_already_suggested(conn):
    poll(conn, EARLY, PIN, soft(2.0))  # about -2%
    assert needs(conn) == []
    poll(conn, EARLY + 5 * M, PIN, soft(2.3))  # +12%, saved as a paper pick while fresh
    assert P.capture(conn, CFG, EARLY + 6 * M) == 1
    assert needs(conn) == []


def test_only_between_t60_and_the_close_and_once(conn):
    poll(conn, EARLY, PIN, soft(2.1))
    assert needs(conn, KO - 65 * M) == []  # too early
    assert needs(conn, KO - 15 * M) == []  # the closing poll's job
    poll(conn, KO - 58 * M, PIN, soft(2.1))  # polled since T-60m (by an extra check or anything else)
    assert needs(conn) == []


def test_off_when_it_has_no_credits(conn):
    poll(conn, EARLY, PIN, soft(2.1))
    off = with_odds(extra_monthly_credits=0)
    assert needs(conn, config=off) == []


def run(conn, now=NOW):
    rep = TickReport(now)
    _extra_checks(conn, CFG, None, rep, ledger(conn, now), 2, now, True, set())
    return [(p.kind, p.status, p.reason) for p in rep.polls]


def test_budget_extra_allowance_then_normal_checks(conn):
    poll(conn, EARLY, PIN, soft(2.1))
    ((kind, status, why),) = run(conn)
    assert (kind, status) == ("extra", "dry-run") and f"event {EV}" in why
    # this month's extra checks have used the allowance
    month = NOW.replace(day=1, hour=1)
    for i in range(CFG.settings.odds_api.extra_monthly_credits // 2):
        conn.execute(
            "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES "
            "('the_odds_api', 'odds:soccer_spain_la_liga', %s, 'ok', %s)",
            (month + i * M, json.dumps({"kind": "extra", "credits": 2})),
        )
    conn.commit()
    ((_, status, why),) = run(conn)
    assert status == "skipped" and "extra checks" in why


def test_budget_normal_reserve_still_applies(conn):
    poll(conn, EARLY, PIN, soft(2.1))
    conn.execute(
        "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES "
        "('the_odds_api', 'odds:manual', %s, 'ok', %s)",
        (NOW - 10 * M, json.dumps({"credits": 100, "remaining": 11})),
    )
    conn.commit()
    ((_, status, why),) = run(conn)
    assert status == "skipped" and "reserve" in why


def test_the_measure_counts_new_picks_per_credit_by_kind(conn):
    poll(conn, EARLY, PIN, soft(2.1))  # scheduled check: near miss, no pick
    poll(conn, KO - 58 * M, PIN, soft(2.3), kind="extra")  # extra check: a suggestion
    assert P.capture(conn, CFG, KO - 56 * M) == 1
    rows = {r["kind"]: r for r in X.report(conn, X.measure_since(conn))}
    assert rows["extra"] == {"kind": "extra", "checks": 1, "credits": 2, "picks": 1, "per_credit": 0.5}
    assert "window" not in rows  # before the first extra check: outside the comparison period
    rows = {r["kind"]: r for r in X.report(conn)}
    assert rows["window"]["picks"] == 0 and rows["window"]["credits"] == 2


def test_rule_fingerprint_changes_with_the_rule():
    other = with_odds(extra_near_gap=0.02)
    assert X.rule_fingerprint(CFG) != X.rule_fingerprint(other)
    assert X.rule_fingerprint(CFG) == X.rule_fingerprint(get_config())
