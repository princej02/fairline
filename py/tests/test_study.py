"""Study helper: answer checks, read-only lookups and the spending cap. Nothing here calls a paid service."""

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import anthropic
import httpx2
import psycopg
import pytest

from fairline.core import db
from fairline.core.config import get_config
from fairline.study import helper as H
from fairline.study import lookups as K
from fairline.study.check import problems

URL = os.environ.get("FAIRLINE_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="FAIRLINE_TEST_DATABASE_URL not set")
NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
RES = {"R1": {"clv": 0.0231, "bets": 12, "price": 2.5, "pnl": -3.75, "when": "2026-12-03 19:30 UTC"}, "R2": {"x": 7}}


@pytest.mark.parametrize("text", [
    "Your CLV is 2.3% over 12 bets. [R1]",
    "1. The price was 2.50. [R1]",
    "You lost 3.75. [R1]",
    "Odds were checked 2026-12-03 at 19:30. [R1]",
    "That is a small sample, so be careful.",
    "It is 7. [R2]",
])  # fmt: skip
def test_numbers_from_lookups_pass(text):
    assert problems(text, RES) == []


@pytest.mark.parametrize("text", [
    "I think it has a 60% chance.",
    "I think it has a 60% chance. [R1]",
    "Your CLV is 2.3%.",  # no lookup named
    "It is 7. [R1]",  # wrong lookup
    "It is 5. [R9]",
    "Stake twenty pounds.",
    "About a fifty percent chance.",
    "Stake ２０. [R1]",  # full-width digits
    "Stake ٢٠. [R1]",
    "It is about ½. [R1]",
    "Your CLV is 2.3% [R1]\nso bet 100",
])  # fmt: skip
def test_made_up_or_unsourced_numbers_fail(text):
    assert problems(text, RES)


def test_bold_and_heading_marks_are_removed_but_nothing_else():
    raw = "## Summary\n**Your CLV is -8.08%.** [R1]\n- 2 bets, so __very__ little. [R1]\nScore 2*3 stays."
    assert H.plain_text(raw) == "Summary\nYour CLV is -8.08%. [R1]\n- 2 bets, so very little. [R1]\nScore 2*3 stays."


def test_every_lookup_takes_no_input_so_nothing_can_be_injected():
    assert {t["name"] for t in K.TOOLS} == set(K.LOOKUPS)
    assert all(
        t["input_schema"]["properties"] == {} and t["input_schema"]["additionalProperties"] is False for t in K.TOOLS
    )


def test_worst_cost_is_above_any_real_cost():
    p = get_config().settings.study.prices["claude-opus-5-5"]
    req = {"max_tokens": 1000, "messages": [{"role": "user", "content": "é" * 100}]}
    assert H.worst_cost(req, p) >= (200 * 4 + 1000 * 20) / 1e6


# ---------------------------------------------------------------- with the test database


def cfg(**kw):
    c = get_config()
    study = c.settings.study.model_copy(update={"enabled": True} | kw)
    settings = c.settings.model_copy(update={"study": study})
    return NS(
        **{k: getattr(c, k) for k in ("competitions", "bookmakers", "root")},
        settings=settings,
        competition=c.competition,
    )


@pytest.fixture(scope="module")
def conn():
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("DROP EXTENSION IF EXISTS timescaledb CASCADE")
        c.execute("CREATE SCHEMA public")
    c = psycopg.connect(URL)
    db.migrate(c)
    db.sync_reference(c, get_config())
    c.commit()
    yield c
    c.close()


@pytest.fixture(autouse=True)
def clean(request, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    if "conn" in request.fixturenames:
        c = request.getfixturevalue("conn")
        c.rollback()
        c.execute("DELETE FROM study_call")
        c.commit()


def connect():
    return psycopg.connect(URL)


def text(t):
    return NS(type="text", text=t)


def call(name, inp=None):
    return NS(type="tool_use", id="t1", name=name, input=inp or {})


def reply(*blocks, stop=None, tin=1000, out=100):
    stop = stop or ("tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn")
    u = NS(input_tokens=tin, output_tokens=out, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    return NS(content=list(blocks), stop_reason=stop, usage=u)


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


def ask(conn, client, config=None, q="How am I doing?", now=NOW):
    return H.ask(conn, config or cfg(), q, now, client, connect)


@needs_db
@pytest.mark.parametrize("sql", [
    "INSERT INTO study_call (model, cost_usd) VALUES ('x', 0)",
    "UPDATE tracked_bet SET stake = 1",
    "DELETE FROM tracked_bet",
    "CREATE TABLE x (i int)",
    "SELECT * FROM study_call",
])  # fmt: skip
def test_lookups_cannot_write_or_read_other_tables(conn, sql):
    denied = (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction)
    with pytest.raises(denied), K.reader(connect) as ro:
        ro.execute(sql)


@needs_db
def test_the_role_itself_cannot_write(conn):
    with connect() as c:
        c.execute("SET ROLE fairline_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE tracked_bet SET stake = 1")


@needs_db
@pytest.mark.parametrize("name", list(K.LOOKUPS))
def test_every_lookup_runs_as_the_read_only_role(conn, name):
    with K.reader(connect) as ro:
        assert isinstance(K.LOOKUPS[name][2](ro, get_config(), NOW), dict)


@needs_db
def test_off_by_default_and_needs_a_key_and_a_price(conn, monkeypatch):
    assert get_config().settings.study.enabled is False
    for config in (get_config(), cfg(model="unknown-model")):
        assert H.status(conn, config, NOW)["available"] is False
        with pytest.raises(H.Unavailable):
            ask(conn, Fake(), config)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    with pytest.raises(H.Unavailable):
        ask(conn, Fake())


@needs_db
def test_a_sourced_answer_is_shown_with_its_lookup(conn):
    f = Fake(reply(call("record")), reply(text("You have 0 bets. [R1]")))
    out = ask(conn, f)
    assert out["answer"] == "You have 0 bets. [R1]" and out["sources"][0]["ref"] == "R1"
    assert out["cost_usd"] == pytest.approx(2 * (1000 * 4 + 100 * 20) / 1e6)
    assert H.spent(conn, NOW) == pytest.approx(out["cost_usd"])
    assert "temperature" not in f.requests[0] and "tool_choice" not in f.requests[0]
    # history is only ever added to
    assert f.requests[1]["messages"][: len(f.requests[0]["messages"])] == f.requests[0]["messages"]


@needs_db
def test_a_made_up_number_gets_one_retry_and_is_then_withheld(conn):
    out = ask(conn, Fake(reply(text("60% chance")), reply(text("61% chance"))))
    assert out["answer"] is None and "not shown" in out["problem"]
    f = Fake(reply(text("60% chance")), reply(text("I cannot give a chance.")))
    out = ask(conn, f)
    assert out["answer"] == "I cannot give a chance."
    assert "Do not mention this check" in f.requests[1]["messages"][-1]["content"]


@needs_db
def test_unknown_lookups_and_inputs_are_refused(conn):
    f = Fake(reply(call("run_sql", {"q": "DROP TABLE x"})), reply(call("my_bets", {"x": 1})), reply(text("Sorry.")))
    out = ask(conn, f)
    assert out["sources"] == [] and f.requests[2]["messages"][-1]["content"][0]["is_error"]


@needs_db
def test_the_cap_stops_a_call_before_it_is_made(conn):
    f = Fake(reply(text("Hi.")))
    with pytest.raises(H.Unavailable, match="cap"):
        ask(conn, f, cfg(monthly_cap_usd=0.01))
    assert f.requests == [] and H.spent(conn, NOW) == 0


@needs_db
def test_spending_can_never_pass_the_cap(conn):
    config = cfg(monthly_cap_usd=0.5)
    for _ in range(50):
        f = Fake(reply(text("Hi."), tin=3000, out=6000))
        try:
            ask(conn, f, config)
        except H.Unavailable:
            break
    else:
        pytest.fail("never stopped")
    assert 0.2 < H.spent(conn, NOW) <= 0.5
    assert H.spent(conn, NOW + timedelta(days=31)) == 0  # a new month starts again


@needs_db
def test_unclear_failures_stay_counted_and_refused_requests_do_not(conn):
    req = httpx2.Request("POST", "https://example.test")
    with pytest.raises(H.Unavailable):
        ask(conn, Fake(anthropic.APITimeoutError(request=req)))
    assert H.spent(conn, NOW) > 0.1
    before = H.spent(conn, NOW)
    err = anthropic.AuthenticationError("no", response=httpx2.Response(401, request=req), body=None)
    with pytest.raises(H.Unavailable) as e:
        ask(conn, Fake(err))
    assert "test-not-a-key" not in str(e.value)
    assert H.spent(conn, NOW) == pytest.approx(before)


@needs_db
@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_cut_off_or_declined_answers_are_not_shown(conn, stop):
    assert ask(conn, Fake(reply(text("Hel"), stop=stop)))["answer"] is None


@needs_db
def test_it_stops_after_the_call_limit(conn):
    f = Fake(*[reply(call("record")) for _ in range(10)])
    assert "steps" in ask(conn, f, cfg(max_calls=3))["problem"] and len(f.requests) == 3


def test_what_is_sent_has_no_notes_or_suggested_stakes():
    import inspect

    src = inspect.getsource(K.my_bets) + inspect.getsource(K.suggested_lines)
    assert ".notes" not in src and "suggested_stake" not in src and ".amount" not in src and "stake.stake" not in src
