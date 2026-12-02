"""Score grids that agree with Pinnacle's prices.

`plain` fits a Dixon-Coles grid (see implied.py); it can miss the draw a little.
`project` moves any starting grid P as little as possible (smallest KL divergence) so that it
matches Pinnacle's devigged 1X2 and goals line exactly. The answer is Q ~ P * exp(sum nu_k * a_k),
found by Newton's method on a convex 3-variable problem.

A goals line can refund all or half the stake (2, 2.25, 2.75), so it is matched on settlement:
at the devigged fair price, the Over must have an expected profit of zero.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from fairline.models.football.implied import NoFit, implied_totals
from fairline.models.football.markets import _quarters, _settle_single, asian_total, one_x_two
from fairline.models.football.scores import score_matrix


@dataclass(frozen=True)
class Grid:
    matrix: np.ndarray  # rows = home goals, cols = away goals
    max_gap: float  # largest miss against Pinnacle's four probabilities


def max_gap(m: np.ndarray, p1x2: dict[str, float], line: float, q_over: float) -> float:
    got = one_x_two(m)
    gaps = [abs(got[k] - p1x2[k]) for k in ("home", "draw", "away")]
    return max(*gaps, abs(asian_total(m, line, "over").effective_prob - q_over))


def plain(p1x2: dict[str, float], line: float, q_over: float, rho: float, max_goals: int = 10) -> Grid:
    f = implied_totals(p1x2, line, q_over, rho, max_goals=max_goals)
    m = score_matrix(f.lambda_home, f.lambda_away, rho, max_goals)
    return Grid(m, max_gap(m, p1x2, line, q_over))


def _over_score(total: np.ndarray, line: float) -> np.ndarray:
    """Settlement of Over per total: 1 win, 0.5 half win, 0 push, -0.5 half loss, -1 loss."""
    q = _quarters(line)
    if q % 2:
        return (_settle_single(total, None, -(q - 1) / 4) + _settle_single(total, None, -(q + 1) / 4)) / 2
    return _settle_single(total, None, -line)


def project(prior: np.ndarray, p1x2: dict[str, float], line: float, q_over: float, tol: float = 1e-9) -> Grid:
    if not 0 < q_over < 1 or min(p1x2.values()) <= 0 or abs(sum(p1x2.values()) - 1) > 1e-6:
        raise NoFit("probabilities out of range")
    i, j = np.indices(prior.shape)
    s = _over_score(i + j, line)
    profit = np.where(s > 0, s * (1 / q_over - 1), s)
    keep = prior > 0
    A = np.stack([(i > j)[keep], (i < j)[keep], profit[keep]]).astype(float)
    target = np.array([p1x2["home"], p1x2["away"], 0.0])
    logp = np.log(prior[keep] / prior.sum())

    def solve(nu):
        z = logp + nu @ A
        top = z.max()
        w = np.exp(z - top)
        return top + np.log(w.sum()) - nu @ target, w / w.sum()

    nu = np.zeros(3)
    value, q = solve(nu)
    for _ in range(60):
        grad = A @ q - target
        if np.abs(grad).max() < tol:
            break
        centred = A - (A @ q)[:, None]
        step = np.linalg.solve((centred * q) @ centred.T + 1e-12 * np.eye(3), grad)
        t = 1.0
        while True:
            new_value, new_q = solve(nu - t * step)
            if new_value <= value - 1e-4 * t * (grad @ step) or t < 1e-6:
                break
            t /= 2
        nu, value, q = nu - t * step, new_value, new_q
    else:
        raise NoFit("the grid did not converge")
    if not np.isfinite(q).all():
        raise NoFit("the grid did not converge")
    m = np.zeros_like(prior, dtype=float)
    m[keep] = q
    return Grid(m, max_gap(m, p1x2, line, q_over))
