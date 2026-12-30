"""P3.4 monthly review: month boundaries, test bets left out, each section's numbers and wording."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg.types.json import Jsonb

from fairline import review as RV
from fairline.core import db
from fairline.core.config import get_config
from fairline.ingest.football_data_co_uk.pipeline import ingest_season
from fairline.ingest.football_data_co_uk.source import Download
from fairline.tracker import service as T
from tests.dbreset import reset

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")]
FIX = Path(__file__).parent / "fixtures"
CFG = get_config()
KO = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
EV = 900601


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
        "OVERRIDING SYSTEM VALUE VALUES (%s, %s, %s, true, %s, %s, 'finished')",
        (EV, season, KO, home, away),
    )
    c.execute("INSERT INTO football_result (event_id, home_goals, away_goals, source) VALUES (%s, 2, 1, 'test')", (EV,))
    c.commit()
    yield c
    c.close()


def seed(conn):
    placed = KO - timedelta(hours=2)
    for stake, test in ((10.0, False), (99.0, True)):  # the test bet must not count anywhere
        T.log_bet(conn, CFG, [T.LegIn(EV, "1X2", "home", 2.2)], "williamhill", stake, placed, strategy="reference",
                  is_test=test)  # fmt: skip
    conn.execute("UPDATE tracked_bet SET created_at = placed_at")  # the fixed dates pass; the real clock must not count
    conn.execute(
        "UPDATE tracked_bet_leg SET close_fair_prob = 0.5, clv = 0.1 WHERE bet_id IN (SELECT id FROM tracked_bet)"
    )
    T.refresh(conn, CFG, NOW)
    conn.execute(  # a paper pick, saved and won
        "INSERT INTO paper_pick (saved_at, rules, event_id, kickoff_at, market, selection, bookmaker, price, "
        "effective_price, polled_at, ref_book, ref_fair_prob, ref_odds_ts, clv, result) VALUES "
        "(%s, 'r', %s, %s, '1X2', 'home', 'williamhill', 2.3, 2.3, %s, 'pinnacle', 0.48, %s, 0.05, 'won')",
        (placed, EV, KO, placed, placed),
    )
    run = conn.execute(
        "INSERT INTO assistant_run (competition, gameweek, first_kickoff, ran_at, trigger, status, cost_usd) "
        "VALUES ('ENG1', '2026-27:15', %s, %s, 'manual', 'ok', 0.06) RETURNING id",
        (KO, placed),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO assistant_pick (run_id, kind, summary, ai_chance, sharp_chance, legs, result, settled_price) "
        "VALUES (%s, 'big', 'x', 0.05, 0.03, %s, 'lost', NULL), (%s, 'short', 'y', 0.4, 0.35, %s, 'won', 3.0)",
        (run, Jsonb([]), run, Jsonb([])),
    )
    for at, kind, credits in ((placed, "window", 2), (placed, "close", 2), (KO - timedelta(days=30), "window", 2)):
        conn.execute(
            "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES ('the_odds_api', 'odds:x', %s, "
            "'ok', %s)",
            (at, json.dumps({"kind": kind, "credits": credits})),
        )
    conn.execute("INSERT INTO study_call (called_at, model, cost_usd) VALUES (%s, 'm', 0.06)", (placed,))
    conn.commit()


def test_a_month_on_one_page(conn):
    seed(conn)
    r = RV.review(conn, CFG, "2026-12", NOW)
    (s,) = r["bets"]["by_strategy"]
    assert (s["strategy"], s["bets"], s["won"], s["staked"]) == ("reference", 1, 1, 10.0)  # the test bet is left out
    assert s["pnl"] == pytest.approx(12.0) and s["avg_clv"] == pytest.approx(0.1) and s["beat_close"] == 1.0
    assert any("first look" in w for w in r["bets"]["words"]) and any("mostly luck" in w for w in r["bets"]["words"])
    assert r["paper"]["saved"] == 1 and r["paper"]["profit"] == pytest.approx(1.3)
    ai = {k["kind"]: k for k in r["ai"]["by_kind"]}
    assert r["ai"]["runs"] == 1 and r["ai"]["cost_usd"] == pytest.approx(0.06)
    assert ai["short"]["profit"] == pytest.approx(2.0) and ai["big"]["profit"] == pytest.approx(-1.0)
    c = r["costs"]
    assert c["odds_used"] == 4 and {k["kind"]: k["credits"] for k in c["by_kind"]} == {"close": 2, "window": 2}
    assert c["ai_spent_usd"] == pytest.approx(0.06) and r["complete"] is False and 0 < r["elapsed"] < 1
    tests = {(t["strategy"], t["kind"]) for t in r["evidence"]["tests"]}
    assert ("reference", "clv") in tests


def test_other_months_and_bounds(conn):
    assert RV.bounds("2026-12") == (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    nov = RV.review(conn, CFG, "2026-11", NOW)
    assert nov["bets"]["by_strategy"] == [] and nov["costs"]["odds_used"] == 2 and nov["complete"] is True
    assert nov["bets"]["words"] == ["No real bets logged this month."]
    assert RV.months(conn, NOW)[:2] == ["2026-12", "2026-11"]
    from fairline.api import schemas as S

    assert S.Review.model_validate(RV.review(conn, CFG, "2026-12", NOW))
