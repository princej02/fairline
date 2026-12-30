"""P3.3 combos in the tracker: one Bet Builder ticket, its grid chance, close estimate, settlement and evidence."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from fairline.core import db
from fairline.core.config import get_config
from fairline.edge import combos as C
from fairline.ingest.football_data_co_uk.pipeline import ingest_season
from fairline.ingest.football_data_co_uk.source import Download
from fairline.models.football import market_grid as G
from fairline.tracker import combo as K
from fairline.tracker import evidence as E
from fairline.tracker import service as T
from tests.dbreset import reset

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")]
FIX = Path(__file__).parent / "fixtures"
CFG = get_config()
KO = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
PLACED = KO - timedelta(hours=2)
M = timedelta(minutes=1)
EV = 900501
OPEN = {"1X2": {"home": 2.0, "draw": 3.6, "away": 3.9}, "OU": {"over": 1.95, "under": 1.95}}
CLOSE = {"1X2": {"home": 1.85, "draw": 3.8, "away": 4.4}, "OU": {"over": 1.85, "under": 2.05}}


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
    for t in ("tracked_bet", "odds_snapshot", "odds_derivation"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM football_result WHERE event_id = %s", (EV,))
    conn.execute("UPDATE event SET status = 'scheduled', starts_at = %s WHERE id = %s", (KO, EV))
    conn.commit()


def pinnacle(conn, at, prices, closing=False):
    for market, line in (("1X2", None), ("OU", 2.5)):
        for sel, price in prices[market].items():
            conn.execute(
                "INSERT INTO odds_snapshot (ts, ts_estimated, event_id, market_id, bookmaker_id, selection, price, "
                "is_closing, source) SELECT %s, false, %s, m.id, b.id, %s, %s, %s, 'the_odds_api' "
                "FROM market m, bookmaker b WHERE m.code = %s AND m.line IS NOT DISTINCT FROM %s AND b.code = 'pinnacle'",
                (at, EV, sel, price, closing, market, line),
            )
    conn.commit()


def finish(conn, hg, ag):
    conn.execute("UPDATE event SET status = 'finished' WHERE id = %s", (EV,))
    conn.execute(
        "INSERT INTO football_result (event_id, home_goals, away_goals, source) VALUES (%s, %s, %s, 'test')",
        (EV, hg, ag),
    )
    conn.commit()


def log(conn, family="result_ou", result="home", other="over", price=3.6, book="williamhill"):
    return K.log_combo(conn, CFG, EV, family, result, other, price, book, 5.0, PLACED)


def bet(conn, bid):
    return conn.execute(
        "SELECT status, pnl::float, strategy, combo_experimental, combo_p_ref, combo_source_line::float, combo_close_p, "
        "combo_clv, combo_clv_note FROM tracked_bet WHERE id = %s",
        (bid,),
    ).fetchone()


def expected(prices, family, result, other):
    """The same grid, built by hand from devigged Pinnacle prices (power devig, as configured)."""
    from fairline.edge.devig import Quote, Snapshot, devig

    def fair(market, ps):
        return devig(Snapshot.validate(market, [Quote(s, p, KO, "pinnacle") for s, p in ps.items()]), "power").probs

    a, b = fair("1X2", prices["1X2"]), fair("OU", prices["OU"])
    grid = G.project(G.plain(a, 2.5, b["over"], -0.03).matrix, a, 2.5, b["over"])
    return next(c.p for c in C.combos(grid.matrix) if (c.family, c.result, c.other) == (family, result, other))


def test_logged_as_one_ticket_with_the_grid_chance(conn):
    pinnacle(conn, PLACED - 30 * M, OPEN)
    bid = log(conn)
    status, _, strategy, exp, p_ref, src, *_ = bet(conn, bid)
    assert (status, strategy, exp, src) == ("open", "combo", False, 2.5)
    assert p_ref == pytest.approx(expected(OPEN, "result_ou", "home", "over"), abs=1e-6)
    legs = conn.execute(
        "SELECT m.code, m.line::float, l.selection, l.price FROM tracked_bet_leg l JOIN market m ON m.id = l.market_id "
        "WHERE bet_id = %s ORDER BY leg_no",
        (bid,),
    ).fetchall()
    assert legs == [("1X2", None, "home", None), ("OU", 2.5, "over", None)]
    assert bet(conn, log(conn, result="draw"))[3] is True  # draw combos stay experimental


def test_close_estimate_and_settlement(conn):
    pinnacle(conn, PLACED - 30 * M, OPEN)
    bid = log(conn)
    pinnacle(conn, KO - 15 * M, CLOSE, closing=True)
    T.refresh(conn, CFG, KO + M)
    _, _, _, _, _, _, close_p, clv, note = bet(conn, bid)
    assert close_p == pytest.approx(expected(CLOSE, "result_ou", "home", "over"), abs=1e-6)
    assert clv == pytest.approx(3.6 * close_p - 1) and note is None
    finish(conn, 2, 1)
    T.refresh(conn, CFG, KO + timedelta(hours=3))
    assert bet(conn, bid)[:2] == ("won", pytest.approx(5.0 * 2.6))


def test_one_leg_lost_loses_and_btts_settles(conn):
    pinnacle(conn, PLACED - 30 * M, OPEN)
    over = log(conn)  # home + over
    btts = log(conn, family="result_btts", other="no", price=4.0)  # home + both teams don't score
    finish(conn, 1, 0)
    T.refresh(conn, CFG, KO + timedelta(hours=3))
    assert bet(conn, over)[:2] == ("lost", -5.0) and bet(conn, btts)[:2] == ("won", pytest.approx(15.0))


def test_postponed_is_void(conn):
    pinnacle(conn, PLACED - 30 * M, OPEN)
    bid = log(conn)
    conn.execute("UPDATE event SET status = 'postponed' WHERE id = %s", (EV,))
    conn.commit()
    T.refresh(conn, CFG, KO + timedelta(hours=CFG.settings.tracker.postponed_void_hours + 1))
    assert bet(conn, bid)[:2] == ("void", 0.0)


def test_without_pinnacle_odds_it_is_logged_with_a_note(conn):
    bid = log(conn)
    _, _, _, _, p_ref, _, _, _, note = bet(conn, bid)
    assert p_ref is None and "Pinnacle" in note


def test_like_for_like_close(conn):
    pinnacle(conn, PLACED - 30 * M, OPEN)
    bid = log(conn)
    conn.execute(
        "UPDATE tracked_bet SET combo_source_line = 3.0 WHERE id = %s", (bid,)
    )  # as if fitted to a derived line
    conn.commit()
    pinnacle(conn, KO - 15 * M, CLOSE, closing=True)  # quoted close only
    T.refresh(conn, CFG, KO + M)
    _, _, _, _, _, _, close_p, clv, note = bet(conn, bid)
    assert close_p is None and clv is None and "like-for-like" in note


def test_rejected_when_not_a_bookmaker_or_after_kickoff(conn):
    with pytest.raises(ValueError, match="exchange"):
        log(conn, book="betfair_ex_uk")
    with pytest.raises(ValueError, match="kicked off"):
        K.log_combo(conn, CFG, EV, "result_ou", "home", "over", 3.6, "williamhill", 5.0, KO)
    with pytest.raises(ValueError, match="unknown combo"):
        log(conn, other="yes")


def test_its_own_evidence_test_and_out_of_the_main_clv(conn):
    pinnacle(conn, PLACED - 30 * M, OPEN)
    bid = log(conn)
    single = T.log_bet(conn, CFG, [T.LegIn(EV, "1X2", "home", 2.1)], "williamhill", 5.0, PLACED, strategy="reference")
    conn.execute("UPDATE tracked_bet SET created_at = placed_at")  # the fixed dates pass; the real clock must not count
    pinnacle(conn, KO - 15 * M, CLOSE, closing=True)
    finish(conn, 2, 1)
    later = KO + timedelta(days=2)
    T.refresh(conn, CFG, later)
    tests = {(t.strategy, t.kind): t for t in E.evidence(conn, CFG, later)}
    assert tests[("combo", "clv")].bets == 1 and tests[("reference", "clv")].bets == 1
    s = T.summary(conn, n_boot=50)
    assert s["clv"]["n"] == 1  # the single only
    assert s["settled"] == 2 and bid != single
