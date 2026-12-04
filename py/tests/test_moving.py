from datetime import UTC, datetime, timedelta

import numpy as np
import polars as pl
import pytest

from fairline.models.football import moving as M
from fairline.models.football.scores import score_matrix

T0 = datetime(2020, 8, 1, tzinfo=UTC)
D = timedelta(days=1)


def row(i, day, h, a, hg, ag, comp="T1"):
    return {"event_id": i, "starts_at": T0 + day * D, "competition": comp, "season": "x", "home_id": h, "away_id": a,
            "home_goals": hg, "away_goals": ag}  # fmt: skip


def league(seed=0, seasons=3, n=12, drift=0.0):
    rng = np.random.default_rng(seed)
    att, dfn = rng.normal(0, 0.3, n), rng.normal(0, 0.3, n)
    rows, i = [], 0
    for y in range(seasons):
        pairs = [(h, a) for h in range(n) for a in range(n) if h != a]
        rng.shuffle(pairs)
        for k, (h, a) in enumerate(pairs):
            hg, ag = rng.poisson(np.exp(0.2 + 0.25 + att[h] - dfn[a])), rng.poisson(np.exp(0.2 + att[a] - dfn[h]))
            rows.append(row(i, 365 * y + 2 * k, h, a, hg, ag))
            i += 1
        att = att + rng.normal(0, drift, n)
    return pl.DataFrame(rows), att, dfn


def test_ratings_find_the_true_strengths():
    df, att, _ = league(seasons=5)
    m = M.Ratings(["T1"], M.MovingSettings(day_var=1e-7, summer_var=0, summer_pull=0), T0)
    for r in df.iter_rows(named=True):
        m.advance(r["starts_at"])
        m.see(r["home_id"], "T1")
        m.see(r["away_id"], "T1")
        m.update(r["home_id"], r["away_id"], "T1", r["home_goals"], r["away_goals"])
    got = np.array([m.mean[m.slot[t]] for t in range(12)])
    sd = np.sqrt([m.cov[m.slot[t], m.slot[t]] for t in range(12)])
    assert np.corrcoef(got, att)[0, 1] > 0.9
    assert 0.5 < np.sqrt((((got - att) / sd) ** 2).mean()) < 1.5  # errors are the size it claims
    assert np.linalg.eigvalsh(m.cov).min() > 0


def test_one_update_matches_brute_force():
    """The Laplace step is close to the exact posterior on a fine grid, for Poisson and for extra spread."""
    for alpha in (0.0, 0.1):
        m = M.Ratings(["T1"], M.MovingSettings(alpha=alpha), T0)
        m.see(1, "T1")
        m.see(2, "T1")
        eta, S, _ = m.log_rates(1, 2, "T1")
        g = np.linspace(-2.5, 2.5, 401)
        X = np.stack(np.meshgrid(eta[0] + g, eta[1] + g, indexing="ij"), -1)
        d = X - eta
        logp = -0.5 * np.einsum("ijk,kl,ijl->ij", d, np.linalg.inv(S), d)
        for k, x in enumerate((3, 0)):
            lam = np.exp(X[..., k])
            logp += x * X[..., k] - (lam if alpha == 0 else (x + 1 / alpha) * np.log1p(alpha * lam))
        p = np.exp(logp - logp.max())
        p /= p.sum()
        exact = np.einsum("ij,ijk->k", p, X)
        m.update(1, 2, "T1", 3, 0)
        got, S2, _ = m.log_rates(1, 2, "T1")
        assert got == pytest.approx(exact, abs=0.06)
        assert S2[0, 0] < S[0, 0] and S2[1, 1] < S[1, 1]


def test_derivatives_match_numbers():
    for alpha in (0.0, 0.08):
        eta = np.array([-0.5, 0.3, 1.0])

        def f(e, alpha=alpha):
            lam = np.exp(e)
            return 2 * e - (lam if alpha == 0 else (2 + 1 / alpha) * np.log1p(alpha * lam))

        h = 1e-4
        g, w = M._goal_terms(2, eta, alpha)
        assert g == pytest.approx((f(eta + h) - f(eta - h)) / (2 * h), abs=1e-6)
        assert w == pytest.approx(-(f(eta + h) - 2 * f(eta) + f(eta - h)) / h**2, abs=1e-5)


def test_future_results_never_change_a_prediction():
    df, _, _ = league(seasons=1)
    target = df.row(80, named=True)
    as_of = {target["event_id"]: target["starts_at"] - 3 * D}
    s = M.MovingSettings()
    a = M.run(df, ["T1"], s, as_of, 2)
    late = pl.col("starts_at") + timedelta(hours=2) > as_of[target["event_id"]]
    wild = df.with_columns(pl.when(late).then(9).otherwise(pl.col("home_goals")).cast(pl.Int64).alias("home_goals"))
    b = M.run(wild, ["T1"], s, as_of, 2)
    assert np.array_equal(a[target["event_id"]][0], b[target["event_id"]][0])
    with pytest.raises(ValueError):
        M.run(df, ["T1"], s, {target["event_id"]: target["starts_at"] + D}, 2)


def test_uncertainty_grows_with_time_and_jumps_in_summer():
    m = M.Ratings(
        ["T1"], M.MovingSettings(day_var=1e-5, summer_var=0.01, summer_pull=0), datetime(2021, 6, 1, tzinfo=UTC)
    )
    m.see(1, "T1")
    k = m.slot[1]
    v0 = m.cov[k, k]
    m.advance(datetime(2021, 6, 30, tzinfo=UTC))
    v1 = m.cov[k, k]
    m.advance(datetime(2021, 7, 2, tzinfo=UTC))
    assert v1 - v0 == pytest.approx(29e-5) and m.cov[k, k] - v1 == pytest.approx(0.01 + 2e-5)


def test_summer_pull_moves_teams_to_the_division_average_and_keeps_it():
    m = M.Ratings(["T1", "T2"], M.MovingSettings(summer_pull=0.5), datetime(2021, 6, 30, tzinfo=UTC))
    for t, c in ((1, "T1"), (2, "T1"), (3, "T2")):
        m.see(t, c)
    m.mean[[m.slot[1], m.slot[2]]] = [0.4, 0.0]
    m.advance(datetime(2021, 7, 1, tzinfo=UTC))
    assert m.mean[[m.slot[1], m.slot[2]]] == pytest.approx([0.3, 0.1])
    assert m.mean[m.slot[3]] == pytest.approx(-0.2)


def test_grids_match_dixon_coles_and_extra_spread_widens_goals():
    a = M.grids(np.array([1.4]), np.array([1.1]), -0.05, 0.0)[0]
    assert a == pytest.approx(score_matrix(1.4, 1.1, -0.05), abs=1e-9)
    k = np.arange(M.G)

    def var(m):
        p = m.sum(1)
        return p @ k**2 - (p @ k) ** 2

    b = M.grids(np.array([1.4]), np.array([1.1]), 0.0, 0.1)[0]
    assert b.sum() == pytest.approx(1) and var(b) == pytest.approx(1.4 + 0.1 * 1.4**2, abs=0.03)


def test_uncertainty_pulls_extreme_chances_in_and_widens_ranges():
    eta = np.array([[0.9, 0.5]] * 2)
    S = np.array([np.eye(2) * 1e-8, np.eye(2) * 0.15])
    p = M.chances(eta, S, M.MovingSettings())
    assert p[:, :3].sum(1) == pytest.approx([1, 1])
    assert p[1, 3] < p[0, 3]
    lo, hi = M.ranges(eta, S, M.MovingSettings())
    assert (hi - lo)[0].max() < 0.01 and (hi - lo)[1].min() > 0.1
