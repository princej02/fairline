import numpy as np
import polars as pl
import pytest

from fairline.backtest import ratings as R


def test_slope_finds_overconfidence():
    rng = np.random.default_rng(0)
    z = rng.normal(0, 1, 40000)
    y = (rng.random(len(z)) < 1 / (1 + np.exp(-z))).astype(float)
    assert R.slope(1 / (1 + np.exp(-z)), y) == pytest.approx(1, abs=0.05)
    assert R.slope(1 / (1 + np.exp(-2 * z)), y) == pytest.approx(0.5, abs=0.03)


def test_extremes_use_the_outer_tenths():
    p = np.linspace(0.01, 0.99, 100)
    e = R.extremes(p, (p > 0.5).astype(float))
    assert e["lowest"] == pytest.approx({"chance": p[:10].mean(), "actual": 0.0})
    assert e["highest"] == pytest.approx({"chance": p[-10:].mean(), "actual": 1.0})


def test_losses_score_the_right_outcomes_and_refuse_different_matches():
    base = pl.DataFrame({"event_id": [1, 2, 3], "home_goals": [2, 1, 0], "away_goals": [1, 1, 1]})
    p = pl.DataFrame({"event_id": [1, 2, 3], "p_home": [0.5] * 3, "p_draw": [0.3] * 3, "p_away": [0.2] * 3, "p_over": [0.6] * 3})  # fmt: skip
    a, b = R.losses(p, base)
    assert a == pytest.approx(-np.log([0.5, 0.3, 0.2]))
    assert b == pytest.approx(-np.log([0.6, 0.4, 0.4]))
    with pytest.raises(ValueError):
        R.losses(p[:2], base)


def test_random_settings_are_fixed_by_the_seed():
    a, b = R.random_settings(True), R.random_settings(False)
    assert a == R.random_settings(True) and len(a) == 80
    assert all(s.alpha == 0 and not s.use_uncertainty for s in b)
