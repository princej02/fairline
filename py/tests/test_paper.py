"""Paper suggestions: saved once from Line Lab, scored against the like-for-like close and the result."""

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
from fairline.ingest.the_odds_api.poll import quoted_keys
from fairline.tracker import evidence as E
from fairline.tracker import paper as P

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")]
FIX = Path(__file__).parent / "fixtures"
CFG = get_config()
KO = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
POLL = KO - timedelta(hours=2, minutes=15)
M = timedelta(minutes=1)
EV = 900301
PIN = ("pinnacle", "1X2", None, {"home": 2.0, "draw": 3.5, "away": 4.0})


def soft(home):
    return ("williamhill", "1X2", None, {"home": home, "draw": 3.3, "away": 3.6})


class Csv:
    def fetch(self, division, season, force=False):
        return Download((FIX / "E0_2425_sample.csv").read_bytes(), True, False, "fixture", None)


@pytest.fixture(scope="module")
def conn():
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("DROP EXTENSION IF EXISTS timescaledb CASCADE")
        c.execute("CREATE SCHEMA public")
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
    conn.execute("DELETE FROM football_result WHERE event_id = %s", (EV,))
    conn.execute("DELETE FROM ingestion_run WHERE source = 'the_odds_api'")
    conn.execute("UPDATE event SET status = 'scheduled', starts_at = %s WHERE id = %s", (KO, EV))
    conn.commit()


def poll(conn, at, *quotes, closing=False):
    rows = []
    for book, market, line, prices in quotes:
        for sel, price in prices.items():
            rows.append({"event_id": EV, "bookmaker": book, "market": market, "line": line})
            conn.execute(
                "INSERT INTO odds_snapshot (ts, ts_estimated, event_id, market_id, bookmaker_id, selection, price, "
                "is_closing, source) SELECT %s, false, %s, m.id, b.id, %s, %s, %s, 'the_odds_api' "
                "FROM market m, bookmaker b WHERE m.code = %s AND m.line IS NOT DISTINCT FROM %s AND b.code = %s "
                "ON CONFLICT DO NOTHING",
                (at - M, EV, sel, price, closing, market, line, book),
            )
    if not closing:
        conn.execute(
            "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES "
            "('the_odds_api', 'odds:soccer_epl', %s, 'ok', %s)",
            (at, json.dumps({"polled_at": at.isoformat(), "quoted": quoted_keys(rows)})),
        )
    conn.commit()


def picks(conn):
    return conn.execute(
        "SELECT selection, price, ref_fair_prob, clv, clv_note, result FROM paper_pick ORDER BY id"
    ).fetchall()


def result(conn, hg, ag):
    conn.execute("UPDATE event SET status = 'finished' WHERE id = %s", (EV,))
    conn.execute(
        "INSERT INTO football_result (event_id, home_goals, away_goals, source) VALUES (%s, %s, %s, 'test')",
        (EV, hg, ag),
    )
    conn.commit()


def test_a_suggestion_is_saved_once_and_never_improved(conn):
    poll(conn, POLL, PIN, soft(2.3))
    assert P.capture(conn, CFG, POLL + 2 * M) == 1
    assert P.capture(conn, CFG, POLL + 7 * M) == 0
    poll(conn, POLL + 30 * M, PIN, soft(2.6))  # a better price later
    assert P.capture(conn, CFG, POLL + 31 * M) == 0
    (p,) = picks(conn)
    assert p[0] == "home" and p[1] == 2.3 and p[2] == pytest.approx(0.49, abs=0.02)


def test_nothing_is_saved_without_a_suggestion_or_after_odds_go_old(conn):
    poll(conn, POLL, PIN, soft(2.0))
    assert P.capture(conn, CFG, POLL + M) == 0
    poll(conn, POLL + 40 * M, PIN, soft(2.3))
    assert P.capture(conn, CFG, POLL + 40 * M + 31 * M) == 0  # suggestion was there, but its odds are old now


def test_scored_against_the_close_and_the_result(conn):
    poll(conn, POLL, PIN, soft(2.3))
    P.capture(conn, CFG, POLL + M)
    assert P.score(conn, CFG, POLL + 10 * M) == {"closes": 0, "results": 0}  # not kicked off
    poll(conn, KO - 5 * M, ("pinnacle", "1X2", None, {"home": 1.9, "draw": 3.6, "away": 4.4}), closing=True)
    assert P.score(conn, CFG, KO + M)["closes"] == 1
    result(conn, 2, 1)
    assert P.score(conn, CFG, KO + 3 * timedelta(hours=1))["results"] == 1
    (p,) = picks(conn)
    assert p[3] > 0 and p[5] == "won"  # 2.3 against a close of about 51%
    s = P.summary(conn)
    assert s["saved"] == s["settled"] == s["won"] == 1 and s["profit"] == pytest.approx(1.3)
    assert s["picks"][0]["match"] and s["beat_close"] == 1.0


def test_a_postponed_match_is_void(conn):
    poll(conn, POLL, PIN, soft(2.3))
    P.capture(conn, CFG, POLL + M)
    conn.execute("UPDATE event SET status = 'postponed' WHERE id = %s", (EV,))
    conn.commit()
    assert P.score(conn, CFG, KO + timedelta(hours=1))["results"] == 0  # may still be played
    P.score(conn, CFG, KO + timedelta(hours=CFG.settings.tracker.postponed_void_hours + 1))
    assert picks(conn)[0][5] == "void"


def test_a_derived_sharp_price_needs_a_like_for_like_close(conn):
    poll(conn, POLL, PIN, soft(2.3))
    P.capture(conn, CFG, POLL + M)
    conn.execute("UPDATE paper_pick SET ref_book = 'pinnacle_derived', ref_source_line = 2.75")
    conn.commit()
    poll(conn, KO - 5 * M, PIN, closing=True)  # quoted close only
    P.score(conn, CFG, KO + M)
    (p,) = picks(conn)
    assert p[3] is None and "no like-for-like close" in p[4]


def test_paper_picks_get_their_own_evidence_test(conn):
    poll(conn, POLL, PIN, soft(2.3))
    P.capture(conn, CFG, POLL + M)
    poll(conn, KO - 5 * M, ("pinnacle", "1X2", None, {"home": 1.9, "draw": 3.6, "away": 4.4}), closing=True)
    result(conn, 0, 1)
    later = KO + timedelta(days=2)
    P.score(conn, CFG, later)
    tests = {(t.strategy, t.kind): t for t in E.evidence(conn, CFG, later)}
    clv, profit = tests[("paper", "clv")], tests[("paper", "profit")]
    assert clv.bets == profit.bets == 1 and clv.e > 1 > profit.e  # beat the close, lost the match
    assert clv.rules == E.rules_fingerprint(CFG.settings.edge)
