import math

import numpy as np
import pytest
from scipy.optimize import minimize

from fairline.backtest.sizing import drawdown, weighted_difference
from fairline.core.config import load_config
from fairline.edge.kelly import binary_outcome, full_kelly
from fairline.edge.optimize import Bet, choose, growth, round_down, solve

CAPS = (0.25, 0.02, 0.02, 0.10)


def bet(k, p, price, ev=None):
    return Bet(str(k), k if ev is None else ev, p, price)


def test_no_cap_binding_gives_fractional_kelly():
    b = [bet(1, 0.52, 2.0), bet(2, 0.36, 2.9)]
    got = solve(b, *CAPS)
    for x in b:
        want = 0.25 * full_kelly(binary_outcome(x.p), x.price)
        assert want < 0.02
        assert got[x.key] == pytest.approx(want, abs=1e-5)


def test_losing_is_in_the_formula_so_stakes_stay_finite_and_no_edge_gets_nothing():
    got = solve([bet(1, 0.5, 2.0), bet(2, 0.4, 2.0), bet(3, 0.9, 1.05), bet(4, 0.6, 2.0)], *CAPS)
    assert got["1"] == got["2"] == got["3"] == 0.0
    assert got["4"] == pytest.approx(0.02, abs=1e-6)


def test_every_cap_holds_with_random_slates_and_open_stakes():
    rng = np.random.default_rng(0)
    for _ in range(25):
        n = int(rng.integers(1, 25))
        price = rng.uniform(1.3, 6, n)
        b = [bet(i, (1 + rng.uniform(-0.05, 0.3)) / price[i], price[i]) for i in range(n)]
        opened = {1: 0.015, 2: 0.03}
        got = solve(b, *CAPS, open_total=0.045, open_by_event=opened)
        assert all(0 <= v <= 0.02 + 1e-12 for v in got.values())
        assert sum(got.values()) <= 0.055 + 1e-12
        for x in b:
            assert got[x.key] <= max(0.0, 0.02 - opened.get(x.event_id, 0)) + 1e-12


def test_full_slate_gets_nothing():
    assert solve([bet(1, 0.6, 2.0)], *CAPS, open_total=0.10) == {"1": 0.0}
    assert solve([], *CAPS) == {}


def test_matches_an_independent_solver_on_many_slates():
    rng = np.random.default_rng(1)
    for slate_cap in (0.02, 0.05, 0.10):
        for _ in range(10):
            n = int(rng.integers(1, 12))
            o = rng.uniform(0.3, 5, n)
            p = (1 + rng.uniform(0.005, 0.15, n)) / (o + 1)
            got = solve([bet(i, p[i], o[i] + 1) for i in range(n)], 0.25, 0.02, 0.02, slate_cap)
            got = np.array([got[str(i)] for i in range(n)])

            def neg(f, p=p, o=o):
                return -1e4 * (p * np.log1p(o * f / 25) + (1 - p) * np.log1p(-f / 25)).sum()

            r = minimize(neg, np.full(n, 0.1), bounds=[(0, 2)] * n, method="SLSQP",
                         constraints={"type": "ineq", "fun": lambda f, c=slate_cap: 100 * c - f.sum()},
                         options={"ftol": 1e-8, "maxiter": 1000})  # fmt: skip
            assert r.success
            assert neg(got * 100) <= r.fun + 1e-4


def test_duplicate_keys_and_two_bets_on_a_match_refused():
    with pytest.raises(ValueError):
        solve([bet(1, 0.6, 2.0), bet(1, 0.6, 2.0)], *CAPS)
    with pytest.raises(ValueError):
        solve([bet("a", 0.6, 2.0, ev=1), bet("b", 0.6, 2.0, ev=1)], *CAPS)


def test_rounding_only_goes_down_and_keeps_exact_pounds():
    assert round_down(0.00999, 1000, 1) == 9
    assert round_down(0.02, 1000, 1) == 20
    assert round_down(0.0199999999999, 1000, 1) == 20
    assert round_down(0.0004, 1000, 1) == 0
    assert round_down(0.0137, 1000, 5) == 10
    with pytest.raises(ValueError):
        round_down(0.01, 1000, 0)


def test_choose_takes_one_option_per_match_by_cautious_growth():
    s = load_config().settings.edge
    single, combo = bet("s", 0.52, 2.0, ev=1), bet("c", 0.30, 4.0, ev=1)
    other = bet("x", 0.40, 2.0, ev=2)  # no edge
    assert [b.key for b in choose([single, combo, other], s)] == ["c"]
    assert [b.key for b in choose([single, bet("c", 0.25, 4.0, ev=1)], s)] == ["s"]  # combo at cautious break-even
    assert choose([single], s, {1: 0.02}) == []


def test_growth_matches_the_formula_at_kelly():
    f = full_kelly(binary_outcome(0.55), 2.0)
    assert growth(0.55, 2.0, 1.0, 1.0) == pytest.approx(0.55 * math.log(1 + f) + 0.45 * math.log(1 - f))


def test_weighted_difference_and_drawdown():
    v = np.array([0.1, -0.1, 0.1, -0.1])
    d, lo, hi = weighted_difference(v, np.array([2.0, 1, 2, 1]), np.ones(4), np.array(["a", "a", "b", "b"]))
    assert d == pytest.approx(0.1 / 3) and lo == pytest.approx(d) and hi == pytest.approx(d)
    # scaling every stake changes nothing
    st, flat, sl = np.array([1.0, 2, 1]), np.array([1.0, -1, -1]), np.array(["a", "b", "c"])
    assert drawdown(st, flat, sl) == pytest.approx(drawdown(st * 7, flat, sl)) == pytest.approx(3 / (4 / 3))
