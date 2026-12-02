"""Evidence scores: false alarms, power, slates, and what is left out."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from fairline.core.config import get_config
from fairline.tracker.evidence import BETTORS, THRESHOLD, EvBet, e_process, rules_fingerprint, run_test, slates

KEY = ("reference", "r1")
D1 = datetime(2026, 8, 1, 15, tzinfo=UTC)
DAY = timedelta(days=1)
LATER = D1 + 30 * DAY
_id = iter(range(1, 10_000))


def bet(ko=D1, profit=1.1, clv=1.05, status="won", events=None, last=None, **kw):
    n = next(_id)
    return EvBet(
        id=n, key=KEY, events=frozenset(events or {n}), first_kickoff=ko, last_kickoff=last or ko,
        logged_at=kw.pop("logged_at", ko - timedelta(hours=1)), status=status, is_test=kw.pop("is_test", False),
        void_by_hand=kw.pop("void_by_hand", False), profit=profit, clv=clv, **kw,
    )  # fmt: skip


def ever_reached(draw, kind, runs, n):
    return np.mean([max(e_process(list(draw(n)), BETTORS[kind])) >= THRESHOLD for _ in range(runs)])


def test_no_edge_rarely_reaches_the_threshold_however_often_you_look():
    rng = np.random.default_rng(1)
    runs = 2000
    limit = 0.05 + 3 * np.sqrt(0.05 * 0.95 / runs)  # simulation error
    assert ever_reached(lambda n: np.exp(rng.normal(-0.005, 0.1, n)), "clv", runs, 400) <= limit  # mean R = 1
    assert ever_reached(lambda n: 3.5 * (rng.random(n) < 1 / 3.5), "profit", runs, 400) <= limit


def test_no_edge_with_streaky_variance_still_holds():
    # variance depends on the past: the case fixed-sample intervals get wrong
    rng = np.random.default_rng(2)

    def draw(n):
        out, hot = [], False
        for _ in range(n):
            x = rng.choice([-1, 1]) * (0.3 if hot else 0.05)
            hot = x < 0
            out.append(1 + x)
        return out

    assert ever_reached(draw, "clv", 2000, 300) <= 0.065


def test_a_real_edge_is_found():
    rng = np.random.default_rng(3)
    assert ever_reached(lambda n: 1.023 + rng.normal(0, 0.1, n), "clv", 200, 600) > 0.9
    assert ever_reached(lambda n: 1.5 * 2 * (rng.random(n) < 0.5), "profit", 200, 400) > 0.9


def test_rate_uses_only_the_past_and_stays_bounded():
    a = e_process([1.1, 0.9, 1.2], BETTORS["clv"])
    b = e_process([1.1, 0.9, 1.2, 0.2], BETTORS["clv"])
    assert b[:3] == a  # a later slate never changes an earlier score
    for bt in BETTORS.values():
        assert bt.rate(50, -5.0, 2.0) == 0.0 and bt.rate(50, 50.0, 50.0) <= bt.cap
    assert e_process([0.0] * 50, BETTORS["profit"])[-1] > 0


def test_bets_on_the_same_day_are_one_step():
    t = run_test(KEY, "profit", [bet(profit=2.0), bet(profit=0.0, status="lost"), bet(D1 + DAY, profit=1.5)], LATER)
    assert (t.slates, t.bets) == (2, 3)
    assert t.path[0] == (date(2026, 8, 1), 1.0)  # mean R of the pair is exactly 1


def test_an_acca_merges_the_days_it_spans():
    single, acca = bet(events={101}), bet(events={101, 102}, last=D1 + 2 * DAY)
    other, last = bet(D1 + DAY, events={103}), bet(D1 + 2 * DAY, events={104})
    assert [(d.day, len(g)) for d, g in slates([single, acca, other, last])] == [(2, 1), (3, 3)]


def test_unfinished_slates_block_later_ones():
    bets = [bet(), bet(D1 + DAY, status="open", profit=None, clv=None), bet(D1 + 2 * DAY)]
    for kind in ("clv", "profit"):
        t = run_test(KEY, kind, bets, LATER)
        assert (t.slates, t.waiting) == (1, 2)


def test_a_day_counts_only_once_it_is_over():
    assert run_test(KEY, "profit", [bet()], D1 + timedelta(hours=3)).slates == 0
    assert run_test(KEY, "profit", [bet()], D1 + DAY).slates == 1


def test_what_is_left_out():
    bets = [
        bet(), bet(is_test=True), bet(status="void"), bet(status="void", void_by_hand=True),
        bet(logged_at=D1), bet(clv=None, clv_missing=True),
    ]  # fmt: skip
    common = {"test": 1, "void": 1, "voided_by_hand": 1, "logged_late": 1}
    clv, profit = run_test(KEY, "clv", bets, LATER), run_test(KEY, "profit", bets, LATER)
    assert clv.left_out == common | {"no_close": 1} and clv.bets == 1
    assert profit.left_out == common and profit.bets == 2


def test_strong_evidence_stays_after_the_score_falls():
    bets = [bet(D1 + i * DAY, clv=1.5) for i in range(12)] + [bet(D1 + i * DAY, clv=0.3) for i in range(12, 20)]
    t = run_test(KEY, "clv", bets, LATER)
    assert t.peak >= THRESHOLD > t.e and t.reached_on is not None


def test_rules_fingerprint_follows_selection_not_staking():
    s = get_config().settings.edge
    assert rules_fingerprint(s) != rules_fingerprint(s.model_copy(update={"min_ev": 0.05}))
    assert rules_fingerprint(s) == rules_fingerprint(s.model_copy(update={"kelly_fraction": 0.1}))


def test_negative_returns_are_refused():
    with pytest.raises(ValueError):
        e_process([-0.1], BETTORS["clv"])
