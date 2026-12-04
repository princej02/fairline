"""Line Lab against TimescaleDB: one poll per match, freshness limits, ranking rules, missing prices."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from fairline.api import services as svc
from fairline.core import db
from fairline.core.config import get_config
from fairline.edge import lines as L
from fairline.ingest.football_data_co_uk.pipeline import ingest_season
from fairline.ingest.football_data_co_uk.source import Download
from fairline.ingest.the_odds_api.poll import quoted_keys

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")]
FIX = Path(__file__).parent / "fixtures"
CFG = get_config()
KO = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
POLL = KO - timedelta(hours=3)
M = timedelta(minutes=1)
FAIR = {"home": 2.0, "draw": 3.5, "away": 4.0}
TOTALS = {"over": 1.95, "under": 1.95}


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
        "OVERRIDING SYSTEM VALUE VALUES (900001, %s, %s, true, %s, %s, 'scheduled')",
        (season, KO, home, away),
    )
    c.commit()
    yield c
    c.close()


@pytest.fixture(autouse=True)
def clean(conn):
    conn.execute("DELETE FROM odds_snapshot WHERE source = 'the_odds_api'")
    conn.execute("DELETE FROM odds_derivation")
    conn.execute("DELETE FROM ingestion_run WHERE source = 'the_odds_api'")
    conn.execute("UPDATE event SET status = 'scheduled' WHERE id = 900001")
    conn.commit()


EV = 900001


def poll(conn, at, *quotes):
    """quotes: (book, market, line, {selection: price}) all priced in one poll at `at`."""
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
    conn.execute(
        "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES "
        "('the_odds_api', 'odds:soccer_epl', %s, 'ok', %s)",
        (at, json.dumps({"polled_at": at.isoformat(), "quoted": quoted_keys(rows)})),
    )
    conn.commit()


def soft(home):
    return ("williamhill", "1X2", None, {"home": home, "draw": 3.3, "away": 3.6})


PIN = ("pinnacle", "1X2", None, FAIR)
PIN_OU = ("pinnacle", "OU", 2.5, TOTALS)


def build(conn, now):
    return L.build(conn, CFG, now)


def test_a_fresh_price_that_beats_the_sharp_price_is_suggested_without_any_model(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    x = build(conn, POLL + 2 * M)
    assert [(s.candidate.selection, s.candidate.bookmaker, s.freshness) for s in x.suggestions] == [
        ("home", "williamhill", "fresh")
    ]
    s = x.suggestions[0]
    assert s.candidate.ev_vs_ref > 0.03 and 0 < s.stake.stake <= CFG.settings.edge.max_stake_pct
    out = svc.lines_out(x, CFG)
    assert out.model_dump_json() and out.suggestions[0].ref_book == "pinnacle"


def test_below_the_value_limit_is_not_suggested(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.0))
    assert build(conn, POLL + M).suggestions == []


def test_above_max_odds_is_not_suggested(conn):
    poll(conn, POLL, ("pinnacle", "1X2", None, {"home": 1.25, "draw": 6.5, "away": 12.0}),
         ("williamhill", "1X2", None, {"home": 1.2, "draw": 6.0, "away": 20.0}))  # fmt: skip
    assert build(conn, POLL + M).suggestions == []


@pytest.mark.parametrize("age,word,n", [(4, "fresh", 1), (5, "ageing", 1), (29, "ageing", 1), (30, "stale", 0)])
def test_freshness_limits(conn, age, word, n):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    x = build(conn, POLL + age * M)
    assert x.matches[0].freshness == word and len(x.suggestions) == n
    assert x.matches[0].combos  # still shown, with its age


def test_prices_from_different_polls_are_never_compared(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.6))
    poll(conn, POLL + 10 * M, PIN, PIN_OU)  # the bookmaker dropped out
    assert build(conn, POLL + 11 * M).suggestions == []


def test_an_unchanged_price_is_as_fresh_as_the_poll(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    conn.execute(  # a later poll that saw the same prices stores no new rows
        "INSERT INTO ingestion_run (source, scope, started_at, status, stats) SELECT source, scope, %s, status, "
        "jsonb_set(stats, '{polled_at}', to_jsonb(%s::text)) FROM ingestion_run WHERE source = 'the_odds_api'",
        (POLL + 60 * M, (POLL + 60 * M).isoformat()),
    )
    conn.commit()
    x = build(conn, POLL + 61 * M)
    assert x.suggestions[0].freshness == "fresh"
    assert x.suggestions[0].candidate.odds_ts == POLL - M


def test_polls_after_now_and_started_matches_are_ignored(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    assert build(conn, POLL - M).matches[0].freshness == "none"
    assert build(conn, KO).matches == []


def test_combos_need_pinnacles_goals_line(conn):
    poll(conn, POLL, PIN, soft(2.0))
    m = build(conn, POLL + M).matches[0]
    assert m.combos == [] and "goals line" in m.no_combos


def test_combo_labels_on_the_tested_line(conn):
    poll(conn, POLL, PIN, PIN_OU)
    m = build(conn, POLL + M).matches[0]
    assert m.source_line == 2.5 and m.max_gap < 1e-6 and len(m.combos) == 12
    assert {v.combo.result for v in m.combos if v.experimental} == {"draw"}
    assert all(v.min_price == pytest.approx(v.combo.break_even * 1.1) for v in m.combos)


def test_combos_use_pinnacles_own_line_and_say_it_is_untested(conn):
    poll(conn, POLL, PIN, ("pinnacle_derived", "OU", 2.5, {"over": 1.8, "under": 2.25}))
    conn.execute(
        "INSERT INTO odds_derivation (event_id, bookmaker_id, is_closing, ts, market_id, source_book_id, source_line, "
        "source_over, source_under, lambda_home, lambda_away, rho, p_over, draw_fit_error, method) "
        "SELECT %s, d.id, false, %s, m.id, s.id, 2.75, 1.95, 1.95, 1.6, 1.2, -0.03, 0.55, 0, 'test' "
        "FROM bookmaker d, bookmaker s, market m "
        "WHERE d.code = 'pinnacle_derived' AND s.code = 'pinnacle' AND m.code = 'OU' AND m.line = 2.5",
        (EV, POLL - M),
    )
    conn.commit()
    m = build(conn, POLL + M).matches[0]
    assert m.source_line == 2.75 and m.combos and all(v.experimental for v in m.combos)


def test_next_poll_is_planned(conn):
    poll(conn, POLL, PIN, PIN_OU)
    assert build(conn, POLL + M).next_polls == [(KO - 20 * M, "ENG1", "close")]


def typed(result, other, price, family="result_ou"):
    return L.TypedPrice(EV, family, result, other, price)


def test_stakes_are_rounded_down_to_whole_pounds(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    s = build(conn, POLL + M).suggestions[0]
    assert s.amount == int(s.amount) and 0 < s.amount <= 20
    assert s.stake.stake == pytest.approx(s.amount / CFG.settings.tracker.bankroll)


def test_a_typed_combo_needs_its_minimum_price_tested_status_and_fresh_odds(conn):
    poll(conn, POLL, PIN, PIN_OU)
    views = {(v.combo.family, v.combo.result, v.combo.other): v for v in build(conn, POLL + M).matches[0].combos}
    low = views["result_ou", "home", "over"].min_price
    draw = views["result_ou", "draw", "under"].min_price

    def picks(t, at=POLL + M):
        return L.build(conn, CFG, at, [t]).combo_picks

    assert picks(typed("home", "over", low * 0.99)) == []
    assert picks(typed("draw", "under", draw * 1.2)) == []  # experimental
    assert picks(typed("home", "over", CFG.settings.edge.acca_max_combined_odds + 1)) == []  # above the cap
    assert picks(typed("home", "over", low * 1.2), POLL + 31 * M) == []  # old odds
    (p,) = picks(typed("home", "over", low * 1.2))
    assert 0 < p.amount <= 20 and p.amount == int(p.amount) and not p.instead_of_single
    assert svc.lines_out(L.build(conn, CFG, POLL + M, [typed("home", "over", low * 1.2)]), CFG).combo_picks


def test_a_match_is_the_single_or_the_combo_never_both(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    low = next(
        v for v in build(conn, POLL + M).matches[0].combos if (v.combo.result, v.combo.other) == ("home", "over")
    )
    x = L.build(conn, CFG, POLL + M, [typed("home", "over", low.min_price * 1.6)])
    assert x.suggestions == [] and x.combo_picks[0].instead_of_single
    x = L.build(conn, CFG, POLL + M, [typed("home", "over", low.min_price * 1.001)])
    assert len(x.suggestions) == 1 and x.combo_picks == []


def test_open_bets_on_the_match_use_up_its_cap(conn):
    poll(conn, POLL, PIN, PIN_OU, soft(2.3))
    before = build(conn, POLL + M).suggestions[0].amount
    bet = conn.execute(
        "INSERT INTO tracked_bet (placed_at, bookmaker_id, stake, price, status) "
        "SELECT %s, id, 18, 2.0, 'open' FROM bookmaker WHERE code = 'williamhill' RETURNING id",
        (POLL,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO tracked_bet_leg (bet_id, leg_no, event_id, market_id, selection, price) "
        "SELECT %s, 1, %s, id, 'home', 2.0 FROM market WHERE code = '1X2'",
        (bet, EV),
    )
    try:
        s = build(conn, POLL + M).suggestions[0]
        assert before > 2 and s.amount == 2 and "match" in s.stake.capped_by
    finally:
        conn.rollback()
