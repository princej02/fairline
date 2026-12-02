"""Pinnacle-matched score grids and same-match combos."""

import numpy as np
import pytest

from fairline.edge import combos as C
from fairline.models.football import market_grid as G
from fairline.models.football.implied import NoFit
from fairline.models.football.markets import asian_total, one_x_two
from fairline.models.football.scores import score_matrix

PRIOR = score_matrix(1.2, 1.2, -0.05)


def market(line, lam=1.7, mu=1.0):
    m = score_matrix(lam, mu, -0.03)
    return one_x_two(m), asian_total(m, line, "over").effective_prob


@pytest.mark.parametrize("line", [2.0, 2.25, 2.5, 2.75, 3.0, 3.25, 3.5])
def test_projection_matches_pinnacle_on_every_kind_of_line(line):
    p, over = market(line)
    g = G.project(PRIOR, p, line, over)
    assert g.max_gap < 1e-7 and g.matrix.sum() == pytest.approx(1) and (g.matrix >= 0).all()
    assert G.plain(p, line, over, -0.03).max_gap < 1e-4


def test_projection_leaves_a_matching_grid_alone():
    m = score_matrix(1.7, 1.0, -0.03)
    p, over = market(2.75)
    assert np.allclose(G.project(m, p, 2.75, over).matrix, m, atol=1e-8)


def test_projection_is_the_smallest_move():
    p, over = market(2.5)
    q = G.project(PRIOR, p, 2.5, over).matrix
    other = score_matrix(1.7, 1.0, -0.03)  # also matches the prices
    kl = lambda a: float((a * np.log(a / PRIOR)).sum())  # noqa: E731
    assert kl(q) < kl(other)


def test_extreme_favourite_and_bad_inputs():
    p, over = market(3.5, 3.6, 0.3)
    assert G.project(PRIOR, p, 3.5, over).max_gap < 1e-6
    with pytest.raises(NoFit):
        G.project(PRIOR, p, 3.5, 1.0)
    with pytest.raises(NoFit):
        G.project(PRIOR, {"home": 0.5, "draw": 0.2, "away": 0.2}, 2.5, 0.5)


def test_combo_sums_and_prices():
    m = score_matrix(1.7, 1.0, -0.03)
    cs = C.combos(m)
    for fam in C.FAMILIES:
        assert sum(c.p for c in cs if c.family == fam) == pytest.approx(1)
    one = C.Combo("result_ou", "home", "over", 0.25, 0.2)
    assert one.break_even == 4.0 and one.min_price(0.10) == pytest.approx(4.4)
    d = {(c.family, c.result, c.other): c for c in cs}
    assert d["result_btts", "draw", "no"].p == pytest.approx(m[0, 0])  # only 0-0
    assert d["result_ou", "home", "over"].p > d["result_ou", "home", "over"].p_independent


def test_exactly_one_combo_of_each_type_happens():
    for hg in range(5):
        for ag in range(5):
            for fam, others in C.FAMILIES.items():
                n = sum(C.happened(fam, r, o[1], hg, ag) for r in C.RESULTS for o in others)
                assert n == 1
                for r in C.RESULTS:
                    for o in others:
                        a, b = C.masks(11)[(fam, r, o[1])]
                        assert C.happened(fam, r, o[1], hg, ag) == bool((a & b)[hg, ag])
