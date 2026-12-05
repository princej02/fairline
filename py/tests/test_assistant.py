"""AI accas: gameweeks, legs, the AI run with its checks and cap, automatic runs and scoring.
Nothing here calls a paid service: a fake client stands in for Anthropic."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2
import psycopg
import pytest

from fairline.assistant import data as D
from fairline.assistant import files as F
from fairline.assistant import run as R
from fairline.assistant import spend as M
from fairline.assistant import view as V
from fairline.core import db
from fairline.core.config import get_config
from fairline.ingest.football_data_co_uk.pipeline import ingest_season
from fairline.ingest.football_data_co_uk.source import Download
from fairline.ingest.the_odds_api.poll import quoted_keys
from tests.dbreset import reset

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")]
FIX = Path(__file__).parent / "fixtures"
KO = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
POLL = KO - timedelta(hours=2, minutes=15)
RUN = KO - timedelta(hours=2)
M1 = timedelta(minutes=1)
N = 7  # matches in the test gameweek


class Csv:
    def fetch(self, division, season, force=False):
        return Download((FIX / "E0_2425_sample.csv").read_bytes(), True, False, "fixture", None)


def cfg(**kw):
    c = get_config()
    a = c.settings.assistant.model_copy(update={"enabled": True} | kw)
    settings = c.settings.model_copy(update={"assistant": a})
    return NS(**{k: getattr(c, k) for k in ("competitions", "bookmakers", "root")}, settings=settings, competition=c.competition)  # fmt: skip


@pytest.fixture(scope="module")
def conn():
    reset(URL)
    c = psycopg.connect(URL)
    db.migrate(c)
    db.sync_reference(c, get_config())
    c.commit()
    ingest_season(c, "ENG1", "2024-25", source=Csv())
    season = c.execute("SELECT season_id FROM event LIMIT 1").fetchone()[0]
    teams = [
        c.execute(
            "INSERT INTO participant (sport_id, kind, name) SELECT id, 'team', %s FROM sport WHERE code = 'football' "
            "RETURNING id",
            (f"Test Team {i}",),
        ).fetchone()[0]
        for i in range(2 * N + 2)
    ]
    for i in range(N):  # one round, Saturday and Sunday
        c.execute(
            "INSERT INTO event (id, season_id, starts_at, kickoff_time_known, home_id, away_id, status, round) "
            "OVERRIDING SYSTEM VALUE VALUES (%s, %s, %s, true, %s, %s, 'scheduled', '20')",
            (900100 + i, season, KO + timedelta(hours=24 * (i // 4)), teams[2 * i], teams[2 * i + 1]),
        )
    c.execute(  # no round: grouped by date
        "INSERT INTO event (id, season_id, starts_at, kickoff_time_known, home_id, away_id, status) "
        "OVERRIDING SYSTEM VALUE VALUES (900200, %s, %s, true, %s, %s, 'scheduled')",
        (season, KO + timedelta(days=5), teams[-2], teams[-1]),
    )
    c.commit()
    yield c
    c.close()


@pytest.fixture(autouse=True)
def clean(conn, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    conn.rollback()
    for t in (
        "assistant_pick",
        "assistant_run",
        "assistant_note",
        "assistant_file",
        "study_call",
        "odds_snapshot",
        "football_result",
    ):
        conn.execute(f"DELETE FROM {t}" + (" WHERE event_id >= 900000" if t == "football_result" else ""))
    conn.execute("DELETE FROM ingestion_run WHERE source = 'the_odds_api'")
    conn.execute("UPDATE event SET status = 'scheduled' WHERE id >= 900000")
    conn.commit()


EVENTS = [900100 + i for i in range(N)]


def poll(conn, at, events=EVENTS):
    rows = []
    for ev in events:
        for book, market, line, prices in (
            ("pinnacle", "1X2", None, {"home": 2.0, "draw": 3.6, "away": 4.0}),
            ("pinnacle", "OU", 2.5, {"over": 1.95, "under": 1.95}),
            ("williamhill", "1X2", None, {"home": 1.95, "draw": 3.4, "away": 3.8}),
            ("williamhill", "OU", 2.5, {"over": 1.9, "under": 1.9}),
            ("skybet", "1X2", None, {"home": 1.9, "draw": 3.5, "away": 3.9}),
            ("betfair_ex_uk", "1X2", None, {"home": 2.1, "draw": 3.7, "away": 4.2}),
        ):
            for sel, price in prices.items():
                rows.append({"event_id": ev, "bookmaker": book, "market": market, "line": line})
                conn.execute(
                    "INSERT INTO odds_snapshot (ts, ts_estimated, event_id, market_id, bookmaker_id, selection, price, "
                    "is_closing, source) SELECT %s, false, %s, m.id, b.id, %s, %s, false, 'the_odds_api' "
                    "FROM market m, bookmaker b WHERE m.code = %s AND m.line IS NOT DISTINCT FROM %s AND b.code = %s "
                    "ON CONFLICT DO NOTHING",
                    (at - M1, ev, sel, price, market, line, book),
                )
    conn.execute(
        "INSERT INTO ingestion_run (source, scope, started_at, status, stats) VALUES "
        "('the_odds_api', 'odds:soccer_epl', %s, 'ok', %s)",
        (at, json.dumps({"polled_at": at.isoformat(), "quoted": quoted_keys(rows)})),
    )
    conn.commit()


def gameweek(conn, now=RUN):
    return next(g for g in D.gameweeks(conn, get_config(), now) if g.round == "20")


def leg(ev, market="1X2", sel="home", chance=0.55):
    return {
        "event_id": ev,
        "market": market,
        "selection": sel,
        "chance": chance,
        "reason": "Notes say both strikers are fit.",
    }


def answer(big=6, short=3, big_acca=None, short_acca=None):
    return {
        "big": big_acca or {"summary": "Six favourites.", "legs": [leg(e, chance=0.62) for e in EVENTS[:big]]},
        "short": short_acca
        or {"summary": "Three short ones.", "legs": [leg(e, "OU2.5", "under", 0.5) for e in EVENTS[:short]]},
    }


def reply(obj, stop="end_turn", tin=4000, out=900):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    u = NS(input_tokens=tin, output_tokens=out, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    return NS(content=[NS(type="thinking", thinking=""), NS(type="text", text=text)], stop_reason=stop, usage=u)


class Fake:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        self.messages = self

    def create(self, **req):
        self.requests.append(req)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def run(conn, client, config=None, now=RUN, trigger="manual"):
    return R.run(conn, config or cfg(), gameweek(conn, now), now, trigger, client)


def picks(conn, run_id):
    return {
        k: dict(zip(("bookmaker", "price", "ai_chance", "sharp_chance", "legs"), rest, strict=True))
        for k, *rest in conn.execute(
            "SELECT kind, bookmaker, price, ai_chance, sharp_chance, legs FROM assistant_pick WHERE run_id = %s",
            (run_id,),
        )
    }


# ---------------------------------------------------------------- gameweeks and legs


def test_gameweeks_follow_the_round_and_fall_back_to_dates(conn):
    gws = D.gameweeks(conn, get_config(), RUN)
    gw = next(g for g in gws if g.round == "20")
    assert gw.key.endswith(":20") and len(gw.matches) == N and gw.first_kickoff == KO
    assert gw.run_at(get_config()) == RUN
    dated = next(g for g in gws if g.round is None)
    assert dated.key.endswith((KO + timedelta(days=5)).date().isoformat())


def test_legs_have_sharp_chances_and_no_exchange_prices(conn):
    poll(conn, POLL)
    legs = D.legs(conn, get_config(), gameweek(conn), RUN)
    home = next(lg for lg in legs if lg.key == (EVENTS[0], "1X2", "home"))
    assert home.prices == {"williamhill": 1.95, "skybet": 1.9}
    assert home.sharp_chance == pytest.approx(0.49, abs=0.02) and home.age == "ageing"  # checked 15 minutes ago
    priced = [lg for lg in legs if lg.prices]
    assert {lg.market for lg in priced} == {"1X2", "OU"} and all(lg.line in (None, 2.5) for lg in priced)
    over = next(lg for lg in legs if lg.key == (EVENTS[0], "OU2.5", "over"))
    assert D.best_book([home, over]) == ("williamhill", pytest.approx(1.95 * 1.9))  # skybet has no O/U


def test_started_matches_are_not_offered(conn):
    poll(conn, POLL)
    legs = D.legs(conn, get_config(), gameweek(conn), KO + M1)
    assert {lg.event_id for lg in legs} == set(EVENTS[4:])


# ---------------------------------------------------------------- the run


def test_a_good_answer_is_stored_with_prices_and_chances_from_code(conn):
    poll(conn, POLL)
    R.save_note(conn, cfg(), "ENG1", gameweek(conn).key, "Salah out. Watkins fit.", RUN)
    f = Fake(reply(answer()))
    rid = run(conn, f)
    p = picks(conn, rid)
    assert p["big"]["bookmaker"] == "williamhill" and p["big"]["price"] == pytest.approx(1.95**6)
    assert p["big"]["ai_chance"] == pytest.approx(0.62**6)
    assert p["big"]["sharp_chance"] == pytest.approx(p["big"]["legs"][0]["sharp_chance"] ** 6)
    assert p["big"]["legs"][0]["flagged"] is True  # 0.62 against about 0.49
    assert p["short"]["price"] == pytest.approx(1.9**3) and p["short"]["legs"][0]["flagged"] is False
    sent = f.requests[0]
    assert "Salah out" in sent["messages"][0]["content"] and "betfair" not in sent["messages"][0]["content"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert "tool_choice" not in sent and "temperature" not in sent
    st = conn.execute("SELECT status, notes_used, cost_usd FROM assistant_run WHERE id = %s", (rid,)).fetchone()
    assert st[0] == "ok" and st[1] == "Salah out. Watkins fit." and float(st[2]) == pytest.approx(M.spent(conn, RUN))


@pytest.mark.parametrize(
    "bad",
    [
        answer(big=5),  # too few legs
        answer(short=5),
        answer(big_acca={"summary": "x", "legs": [leg(EVENTS[0])] * 6}),  # one match twice
        answer(short_acca={"summary": "x", "legs": [leg(1, chance=0.5), leg(EVENTS[1])]}),  # not offered
        answer(short_acca={"summary": "x", "legs": [leg(EVENTS[0], chance=1.0), leg(EVENTS[1])]}),
        "not json",
    ],
)
def test_a_broken_answer_gets_one_retry(conn, bad):
    poll(conn, POLL)
    f = Fake(reply(bad), reply(answer()))
    rid = run(conn, f)
    assert set(picks(conn, rid)) == {"big", "short"} and "Automatic check" in f.requests[1]["messages"][-1]["content"]
    f = Fake(reply(bad), reply(bad))
    rid = run(conn, f)
    assert picks(conn, rid) == {}
    assert "twice" in conn.execute("SELECT problem FROM assistant_run WHERE id = %s", (rid,)).fetchone()[0]


def test_too_few_priced_matches_fails_without_calling(conn):
    poll(conn, POLL, EVENTS[:3])
    f = Fake()
    rid = run(conn, f)
    assert (
        f.requests == []
        and "fewer than" in conn.execute("SELECT problem FROM assistant_run WHERE id = %s", (rid,)).fetchone()[0]
    )


def test_off_no_key_or_no_price_stores_nothing(conn, monkeypatch):
    poll(conn, POLL)
    for config in (cfg(enabled=False), cfg(model="unknown")):
        with pytest.raises(M.Unavailable):
            run(conn, Fake(), config)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    with pytest.raises(M.Unavailable):
        run(conn, Fake())
    assert conn.execute("SELECT count(*) FROM assistant_run").fetchone()[0] == 0


def test_the_cap_stops_the_call_and_stores_nothing(conn):
    poll(conn, POLL)
    f = Fake(reply(answer()))
    with pytest.raises(M.Unavailable, match="cap"):
        run(conn, f, cfg(monthly_cap_usd=0.05))
    assert f.requests == [] and M.spent(conn, RUN) == 0
    assert conn.execute("SELECT count(*) FROM assistant_run").fetchone()[0] == 0


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_declined_or_cut_off_runs_fail_and_count_their_cost(conn, stop):
    poll(conn, POLL)
    rid = run(conn, Fake(reply("{", stop=stop)))
    assert conn.execute("SELECT status FROM assistant_run WHERE id = %s", (rid,)).fetchone()[0] == "failed"
    assert M.spent(conn, RUN) > 0


def test_service_errors(conn):
    poll(conn, POLL)
    req = httpx2.Request("POST", "https://example.test")
    bad_key = anthropic.AuthenticationError("no", response=httpx2.Response(401, request=req), body=None)
    rid = run(conn, Fake(bad_key))
    assert M.spent(conn, RUN) == 0  # turned down, so not billed
    run(conn, Fake(anthropic.APITimeoutError(request=req)))
    assert M.spent(conn, RUN) > 0.05  # may have been billed: the most it could cost stays counted
    assert conn.execute("SELECT status FROM assistant_run WHERE id = %s", (rid,)).fetchone()[0] == "failed"


def test_notes_are_limited(conn):
    with pytest.raises(ValueError):
        R.save_note(conn, cfg(notes_max_chars=100), "ENG1", "x", "a" * 101, RUN)


# ---------------------------------------------------------------- automatic runs


def test_automatic_run_happens_once_and_only_in_its_window(conn):
    poll(conn, POLL)
    assert R.due(conn, cfg(), RUN - M1, Fake()) == []
    f = Fake(reply(answer()), reply(answer()))
    assert len(R.due(conn, cfg(), RUN, f)) == 1
    assert R.due(conn, cfg(), RUN + 10 * M1, f) == [] and len(f.requests) == 1
    assert R.due(conn, cfg(enabled=False), RUN, Fake()) == []


# ---------------------------------------------------------------- scoring


def result(conn, ev, hg, ag):
    conn.execute("UPDATE event SET status = 'finished' WHERE id = %s", (ev,))
    conn.execute(
        "INSERT INTO football_result (event_id, home_goals, away_goals, source) VALUES (%s, %s, %s, 'test') "
        "ON CONFLICT (event_id) DO UPDATE SET home_goals = EXCLUDED.home_goals, away_goals = EXCLUDED.away_goals",
        (ev, hg, ag),
    )
    conn.commit()


def test_accas_are_scored_with_void_legs_taken_out(conn):
    poll(conn, POLL)
    rid = run(conn, Fake(reply(answer(big=6, short=2))))
    later = KO + timedelta(days=4)
    for ev in EVENTS[:2]:
        result(conn, ev, 1, 0)  # home wins, under 2.5
    assert R.settle(conn, KO + timedelta(hours=3)) == 1  # short decided; big still waiting
    for ev in EVENTS[2:5]:
        result(conn, ev, 2, 1)
    conn.execute("UPDATE event SET status = 'postponed' WHERE id = %s", (EVENTS[5],))
    conn.commit()
    assert R.settle(conn, later) == 1
    got = {k: v for k, *v in conn.execute("SELECT kind, result, settled_price FROM assistant_pick WHERE run_id = %s", (rid,))}  # fmt: skip
    assert got["short"] == ["won", pytest.approx(1.9**2)]
    assert got["big"] == ["won", pytest.approx(1.95**5)]
    rec = {r["kind"]: r for r in V.record(conn)}
    assert rec["big"]["won"] == 1 and rec["big"]["profit"] == pytest.approx(1.95**5 - 1)


def test_one_losing_leg_loses_the_acca(conn):
    poll(conn, POLL)
    run(conn, Fake(reply(answer(short=2))))
    result(conn, EVENTS[0], 0, 3)  # away win and over 2.5: both accas have a losing leg
    R.settle(conn, KO + timedelta(hours=3))
    assert {r[0] for r in conn.execute("SELECT result FROM assistant_pick")} == {"lost"}


# ---------------------------------------------------------------- more markets and close matches


def test_more_markets_have_exact_or_estimated_chances_and_no_prices(conn):
    poll(conn, POLL)
    legs = {lg.key: lg for lg in D.legs(conn, get_config(), gameweek(conn), RUN)}
    ev = EVENTS[0]
    h, d, a = (legs[(ev, "1X2", s)].sharp_chance for s in ("home", "draw", "away"))
    assert legs[(ev, "DC", "home_draw")].sharp_chance == pytest.approx(h + d)
    assert legs[(ev, "DC", "home_away")].sharp_chance == pytest.approx(h + a)
    assert legs[(ev, "DNB", "home")].sharp_chance == pytest.approx(h / (h + a))
    yes, no = legs[(ev, "BTTS", "yes")], legs[(ev, "BTTS", "no")]
    assert yes.sharp_chance + no.sharp_chance == pytest.approx(1) and yes.source == "score_grid"
    over = [legs[(ev, f"OU{x}", "over")].sharp_chance for x in ("1.5", "2.5", "3.5")]
    assert over[0] > over[1] > over[2] and over[1] == pytest.approx(legs[(ev, "OU2.5", "over")].sharp_chance)
    assert legs[(ev, "DC", "home_draw")].prices == {} and legs[(ev, "DC", "home_draw")].best == (None, None)
    assert legs[(ev, "DC", "home_draw")].source == "pinnacle"


def test_close_matches_are_marked_for_the_ai(conn):
    poll(conn, POLL)
    gw = gameweek(conn)
    options = D.legs(conn, get_config(), gw, RUN)
    draw = D.match_odds(options)[EVENTS[0]]["draw"]  # about 0.27 in this data
    body = json.loads(R.prompt(gw, options, {}, "", RUN, close_draw=draw - 0.01).split("\n")[1])
    m = next(x for x in body["matches"] if x["event_id"] == EVENTS[0])
    assert m["close_match"] is True and m["draw_chance"] == pytest.approx(draw, abs=0.001)
    assert R.close_matches(options, draw + 0.01) == {}
    dc = next(x for x in m["legs"] if x["market"] == "DC" and x["selection"] == "home_draw")
    assert dc["bookmaker_price"] is None and dc["fair_odds"] > 1 and dc["chance_from"] == "Pinnacle"


def test_an_acca_with_legs_you_price_settles_with_void_draw_no_bet(conn):
    poll(conn, POLL)
    short = {"summary": "A double chance and a draw no bet.",
             "legs": [leg(EVENTS[0], "DC", "home_draw", 0.8), leg(EVENTS[1], "DNB", "away", 0.4)]}  # fmt: skip
    f = Fake(reply(answer(short_acca=short)))
    rid = run(conn, f)
    p = picks(conn, rid)["short"]
    assert p["bookmaker"] is None and p["price"] is None  # you check the price
    assert p["legs"][0]["fair_odds"] == pytest.approx(1 / p["legs"][0]["sharp_chance"])
    for ev in EVENTS[:2]:
        result(conn, ev, 1, 1)  # a draw: double chance home_draw wins, draw no bet is void
    R.settle(conn, KO + timedelta(hours=3))
    assert conn.execute("SELECT result, settled_price FROM assistant_pick WHERE run_id = %s AND kind = 'short'",
                        (rid,)).fetchone() == ("won", None)  # fmt: skip


def test_tracker_settles_double_chance_and_draw_no_bet():
    from fairline.tracker.service import leg_result

    t, w = KO, timedelta(hours=48)
    assert leg_result("DNB", "home", None, "finished", t, t, 1, 1, t, w) == "void"
    assert leg_result("DNB", "away", None, "finished", t, t, 0, 2, t, w) == "won"
    assert leg_result("DC", "draw_away", None, "finished", t, t, 0, 1, t, w) == "won"
    assert leg_result("DC", "home_away", None, "finished", t, t, 2, 2, t, w) == "lost"


# ---------------------------------------------------------------- leg results and replacements


def test_each_leg_gets_its_result_as_soon_as_its_match_ends(conn):
    poll(conn, POLL)
    rid = run(conn, Fake(reply(answer())))
    result(conn, EVENTS[0], 2, 0)  # home win, under 2.5: both first legs win
    assert R.settle(conn, KO + timedelta(hours=3)) == 0  # nothing settled yet
    big = picks(conn, rid)["big"]["legs"]
    assert big[0]["result"] == "won" and all(x["result"] is None for x in big[1:])
    result(conn, EVENTS[1], 0, 1)  # away win: the big acca's second leg loses
    assert R.settle(conn, KO + timedelta(hours=3)) == 1
    big = picks(conn, rid)["big"]["legs"]
    assert [x["result"] for x in big[:3]] == ["won", "lost", None]
    assert conn.execute("SELECT result FROM assistant_pick WHERE run_id = %s AND kind = 'big'", (rid,)).fetchone() == (
        "lost",
    )


def test_a_lost_acca_is_replaced_from_matches_not_started(conn):
    poll(conn, POLL)
    run(conn, Fake(reply(answer())))
    result(conn, EVENTS[0], 0, 3)  # away win and over: both accas lose on their first leg
    later = KO + timedelta(hours=3)  # the 4 Saturday matches have started; 3 Sunday ones are left
    R.settle(conn, later)
    key = gameweek(conn).key
    assert R.needs_replacing(conn, "ENG1", key) == ("big", "short")
    short = {"short": {"summary": "Two Sunday games.", "legs": [leg(e, "1X2", "home", 0.55) for e in EVENTS[4:6]]}}
    f = Fake(reply(short))
    (rid,) = R.replace_lost(conn, cfg(), later, f)  # 3 matches left: too few for a big acca, enough for a short one
    sent = f.requests[0]
    assert sent["output_config"]["format"]["schema"]["required"] == ["short"]
    assert "only the short acca" in sent["messages"][0]["content"]
    assert {
        e for e in (x["event_id"] for x in json.loads(sent["messages"][0]["content"].split("\n")[1])["matches"])
    } == set(EVENTS[4:])
    row = conn.execute("SELECT trigger, kinds, status FROM assistant_run WHERE id = %s", (rid,)).fetchone()
    assert row == ("replacement", ["short"], "ok") and set(picks(conn, rid)) == {"short"}
    assert R.needs_replacing(conn, "ENG1", key) == ("big",)
    assert R.replace_lost(conn, cfg(), later, Fake()) == []  # big still cannot be replaced; no call made


def test_replacements_are_limited(conn):
    poll(conn, POLL)
    run(conn, Fake(reply(answer())))
    result(conn, EVENTS[0], 0, 3)
    R.settle(conn, KO + timedelta(hours=3))
    assert R.replace_lost(conn, cfg(max_replacements=0), KO + timedelta(hours=3), Fake()) == []
    assert R.replace_lost(conn, cfg(enabled=False), KO + timedelta(hours=3), Fake()) == []


# ---------------------------------------------------------------- page and API


def test_page_shows_status_notes_runs_and_singles(conn):
    poll(conn, POLL)
    R.save_note(conn, cfg(), "ENG1", gameweek(conn).key, "Notes.", RUN)
    run(conn, Fake(reply(answer())))
    page = V.page(conn, cfg(), RUN)
    gw = next(g for g in page["gameweeks"] if g["round"] == "20")
    assert gw["notes"] == "Notes." and gw["runs"][0]["status"] == "ok" and len(gw["runs"][0]["picks"]) == 2
    assert page["status"]["available"] is True
    from fairline.api import schemas as S

    assert S.AssistantPage.model_validate(page)


def test_worst_cost_is_above_any_real_cost():
    p = get_config().settings.assistant.prices["claude-opus-5-5"]
    req = {"max_tokens": 1000, "messages": [{"role": "user", "content": "é" * 100}]}
    assert M.worst_cost(req, p) >= (200 * 4 + 1000 * 20) / 1e6


# ---------------------------------------------------------------- research files


def test_files_are_sent_after_the_notes_and_recorded_on_the_run(conn):
    poll(conn, POLL)
    key = gameweek(conn).key
    R.save_note(conn, cfg(), "ENG1", key, "Typed note.", RUN)
    F.add(conn, cfg(), "ENG1", key, "xg-week20.md", "# xG\nArsenal 2.1 xG", RUN - timedelta(hours=3))
    F.add(conn, cfg(), "ENG1", key, "injuries.txt", "Saka doubtful", RUN - timedelta(hours=1))
    F.add(conn, cfg(), "ESP1", key, "other-league.md", "Not this league", RUN)
    f = Fake(reply(answer()))
    rid = run(conn, f)
    sent = f.requests[0]["messages"][0]["content"]
    assert sent.index("Typed note.") < sent.index("## File: xg-week20.md") < sent.index("## File: injuries.txt")
    assert "Not this league" not in sent
    used, notes = conn.execute("SELECT files_used, notes_used FROM assistant_run WHERE id = %s", (rid,)).fetchone()
    assert [u["name"] for u in used] == ["xg-week20.md", "injuries.txt"] and "Saka doubtful" in notes
    # deleting a file later keeps what the run read
    assert F.remove(conn, used[0]["id"]) is True and F.remove(conn, used[0]["id"]) is False
    page = V.page(conn, cfg(), RUN)
    gw = next(g for g in page["gameweeks"] if g["gameweek"] == key and g["competition"] == "ENG1")
    assert gw["runs"][0]["files_used"] == ["xg-week20.md", "injuries.txt"]
    assert [x["name"] for x in gw["files"]] == ["injuries.txt"]
    assert [x["name"] for x in page["files"]] == ["other-league.md", "injuries.txt"]  # history, newest first
    from fairline.api import schemas as S

    assert S.AssistantPage.model_validate(page)


def test_files_are_checked_and_limited(conn):
    key = gameweek(conn).key
    with pytest.raises(ValueError, match="only .md"):
        F.add(conn, cfg(), "ENG1", key, "notes.pdf", "x", RUN)
    with pytest.raises(ValueError, match="empty"):
        F.add(conn, cfg(), "ENG1", key, "blank.md", "  \n ", RUN)
    with pytest.raises(ValueError, match="unknown league"):
        F.add(conn, cfg(), "XXX9", key, "a.md", "x", RUN)
    small = cfg(files_max_chars=100)
    F.add(conn, small, "ENG1", key, "a.md", "a" * 60, RUN)
    with pytest.raises(ValueError, match="40 more"):
        F.add(conn, small, "ENG1", key, "b.md", "b" * 41, RUN)
    assert F.add(conn, small, "ENG1", key, "../../c.md", "c" * 40, RUN)
    assert {x["name"] for x in F.listing(conn, "ENG1", key)} == {"a.md", ".._.._c.md"}  # no paths kept
    assert F.body(conn, F.listing(conn, "ENG1", key)[0]["id"]) == "c" * 40
