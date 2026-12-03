"""Team ratings that move over time, with their uncertainty.

Failed its test (docs/ratings-test.md), so nothing in the app uses it: Dixon-Coles is still the model.

Every team has an attack and a defence, and every division a scoring rate and a home advantage. All
are tracked together as one Gaussian (mean and full covariance):

    log goals_home = mu_d + home_d + att_i - def_j        log goals_away = mu_d + att_j - def_i

- Each day, ratings get a little less certain (random walk). Each summer they are pulled towards
  their division's average and get less certain again.
- Each result updates them: a Laplace step on the two log-rates, with Poisson or negative-binomial goals.
- A prediction averages score grids over the uncertainty in the two log-rates, so shaky ratings give
  less extreme chances. The low-score correction is the same as Dixon-Coles.

Only results known at `as_of` are used (kickoff + result_delay_hours).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import polars as pl
from scipy.special import gammaln

MU0, MU_SD = 0.25, 0.3
HOME0, HOME_SD = 0.25, 0.15
DIV_DRIFT = 2e-5  # variance per day of division scoring rate and home advantage
NEW_TEAM_QUANTILE = 0.25  # a team we have never seen starts weak for its division
G = 11  # goals 0..10


@dataclass(frozen=True)
class MovingSettings:
    team_sd: float = 0.30  # uncertainty of a team with no history
    tier_gap: float = 0.20  # how much weaker second-tier teams start, in attack and in defence
    day_var: float = 1e-5  # rating variance added per day
    summer_var: float = 0.005  # and per summer
    summer_pull: float = 0.10  # share of the distance to the division average removed each summer
    rho: float = -0.05
    alpha: float = 0.0  # extra goal variance: mean + alpha * mean^2. 0 is Poisson
    use_uncertainty: bool = True  # average predictions over rating uncertainty


def _goal_terms(x: float, eta: np.ndarray, alpha: float) -> tuple[np.ndarray, np.ndarray]:
    """Derivative and curvature (positive) of the log chance of x goals, in the log-rate."""
    lam = np.exp(eta)
    if alpha <= 0:
        return x - lam, lam
    d = 1 + alpha * lam
    return (x - lam) / d, lam * (1 + alpha * x) / d**2


class Ratings:
    def __init__(self, tiers: list[str], s: MovingSettings, start: datetime):
        self.s = s
        self.tiers = tiers
        self.clock = start
        k = len(tiers)
        self.mean = np.r_[np.full(k, MU0), np.full(k, HOME0)]
        self.cov = np.diag(np.r_[np.full(k, MU_SD**2), np.full(k, HOME_SD**2)])
        self.slot: dict[int, int] = {}  # team -> index of attack; defence is next
        self.division: dict[int, int] = {}

    def _add(self, team: int, div: int) -> None:
        peers = [self.slot[t] for t, d in self.division.items() if d == div]
        n = len(self.mean)
        if len(peers) >= 10:
            start = [np.quantile(self.mean[peers], NEW_TEAM_QUANTILE), np.quantile(self.mean[np.array(peers) + 1], NEW_TEAM_QUANTILE)]  # fmt: skip
        else:
            start = [-self.s.tier_gap * div] * 2
        self.mean = np.r_[self.mean, start]
        cov = np.zeros((n + 2, n + 2))
        cov[:n, :n] = self.cov
        cov[n, n] = cov[n + 1, n + 1] = self.s.team_sd**2
        self.cov = cov
        self.slot[team] = n

    def see(self, team: int, competition: str) -> None:
        div = self.tiers.index(competition)
        if team not in self.slot:
            self._add(team, div)
        self.division[team] = div

    def _summer(self) -> None:
        n = len(self.mean)
        pull = self.s.summer_pull
        A = np.eye(n)
        for div in range(len(self.tiers)):
            base = np.array([self.slot[t] for t, d in self.division.items() if d == div], dtype=int)
            for ix in (base, base + 1):
                if len(ix):
                    A[np.ix_(ix, ix)] = (1 - pull) * np.eye(len(ix)) + pull / len(ix)
        self.mean = A @ self.mean
        self.cov = A @ self.cov @ A.T
        ix = np.arange(2 * len(self.tiers), n)
        self.cov[ix, ix] += self.s.summer_var

    def advance(self, to: datetime) -> None:
        """Move the clock: drift for the days passed, plus any 1 July crossed."""
        days = (to - self.clock).total_seconds() / 86400
        if days <= 0:
            return
        for year in range(self.clock.year, to.year + 1):
            july = datetime(year, 7, 1, tzinfo=to.tzinfo)
            if self.clock < july <= to:
                self._summer()
        k = 2 * len(self.tiers)
        ix = np.arange(len(self.mean))
        self.cov[ix, ix] += np.where(ix < k, DIV_DRIFT, self.s.day_var) * days
        self.clock = to

    def _rows(self, home: int, away: int, div: int) -> tuple[list[int], list[int]]:
        k = len(self.tiers)
        h, a = self.slot[home], self.slot[away]
        return [div, k + div, h, a + 1], [div, a, h + 1]

    def log_rates(self, home: int, away: int, competition: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Mean and covariance of (log home rate, log away rate), and cov * H' for updating."""
        ih, ia = self._rows(home, away, self.tiers.index(competition))
        c, m = self.cov, self.mean
        ph = c[:, ih] @ np.array([1.0, 1, 1, -1])
        pa = c[:, ia] @ np.array([1.0, 1, -1])
        eta = np.array([m[ih] @ [1, 1, 1, -1], m[ia] @ [1, 1, -1]])
        PH = np.stack([ph, pa], axis=1)
        S = np.array([ph[ih] @ [1, 1, 1, -1], pa[ih] @ [1, 1, 1, -1], pa[ia] @ [1, 1, -1]])
        return eta, np.array([[S[0], S[1]], [S[1], S[2]]]), PH

    def update(self, home: int, away: int, competition: str, hg: int, ag: int) -> None:
        prior, S, PH = self.log_rates(home, away, competition)
        Si = np.linalg.inv(S)
        goals = np.array([hg, ag], float)
        eta = prior.copy()
        for _ in range(30):  # Newton to the most likely log-rates given the prior and the score
            g, w = _goal_terms(goals, eta, self.s.alpha)
            step = np.linalg.solve(np.diag(w) + Si, g - Si @ (eta - prior))
            eta = eta + np.clip(step, -1, 1)
            if np.abs(step).max() < 1e-9:
                break
        _, w = _goal_terms(goals, eta, self.s.alpha)
        self.mean = self.mean + PH @ (Si @ (eta - prior))
        self.cov = self.cov - PH @ np.linalg.solve(np.diag(1 / w) + S, PH.T)
        self.cov = (self.cov + self.cov.T) / 2


def run(
    matches: pl.DataFrame, tiers: list[str], s: MovingSettings, as_ofs: dict[int, datetime], delay_hours: float
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """event -> (mean, covariance) of the two log-rates, from results known at that event's as_of."""
    played = [r for r in matches.sort("starts_at", "event_id").iter_rows(named=True)]
    known = [r for r in played if r["home_goals"] is not None and r["away_goals"] is not None]
    wanted = sorted(
        (r for r in played if r["event_id"] in as_ofs), key=lambda r: (as_ofs[r["event_id"]], r["event_id"])
    )
    if not known:
        return {}
    m = Ratings(tiers, s, known[0]["starts_at"])
    delay = timedelta(hours=delay_hours)
    out, i = {}, 0
    for r in wanted:
        t = as_ofs[r["event_id"]]
        if t > r["starts_at"]:
            raise ValueError(f"event {r['event_id']}: predicted after kickoff")
        while i < len(known) and known[i]["starts_at"] + delay <= t:
            x = known[i]
            m.advance(x["starts_at"])
            m.see(x["home_id"], x["competition"])
            m.see(x["away_id"], x["competition"])
            m.update(x["home_id"], x["away_id"], x["competition"], x["home_goals"], x["away_goals"])
            i += 1
        m.advance(t)
        # the fixture list says which division a team is in this season
        m.see(r["home_id"], r["competition"])
        m.see(r["away_id"], r["competition"])
        eta, S, _ = m.log_rates(r["home_id"], r["away_id"], r["competition"])
        out[r["event_id"]] = (eta, S)
    return out


def grids(lam: np.ndarray, mu: np.ndarray, rho: float, alpha: float) -> np.ndarray:
    """Score grids for arrays of rates: shape S + (G, G), each summing to 1."""
    k = np.arange(G)

    def pmf(rate):
        r = rate[..., None]
        if alpha <= 0:
            return np.exp(k * np.log(r) - r - gammaln(k + 1))
        n = 1 / alpha
        return np.exp(gammaln(k + n) - gammaln(n) - gammaln(k + 1) + n * np.log(n / (n + r)) + k * np.log(r / (n + r)))

    m = pmf(lam)[..., :, None] * pmf(mu)[..., None, :]
    m[..., 0, 0] *= np.maximum(1 - lam * mu * rho, 0.0)
    m[..., 0, 1] *= np.maximum(1 + lam * rho, 0.0)
    m[..., 1, 0] *= np.maximum(1 + mu * rho, 0.0)
    m[..., 1, 1] *= max(1 - rho, 0.0)
    return m / m.sum(axis=(-2, -1), keepdims=True)


_I, _J = np.indices((G, G))
MASKS = np.stack([_I > _J, _I == _J, _I < _J, _I + _J > 2.5]).reshape(4, -1).astype(float)  # home draw away over
_NODE, _WEIGHT = np.polynomial.hermite_e.hermegauss(5)
_WEIGHT = _WEIGHT / _WEIGHT.sum()


def _points(eta: np.ndarray, S: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rates at standard-normal points z (P, 2), for each match: shapes (N, P)."""
    L = np.linalg.cholesky(S + 1e-12 * np.eye(2))
    x = eta[:, None, :] + np.einsum("nij,pj->npi", L, z)
    x = np.minimum(x, 2.0)  # 7.4 goals: keeps far tails on the grid
    return np.exp(x[..., 0]), np.exp(x[..., 1])


def chances(eta: np.ndarray, S: np.ndarray, s: MovingSettings, chunk: int = 2000) -> np.ndarray:
    """(N, 4): home, draw, away, over 2.5."""
    if not s.use_uncertainty:
        return grids(np.exp(eta[:, 0]), np.exp(eta[:, 1]), s.rho, s.alpha).reshape(len(eta), -1) @ MASKS.T
    z = np.stack(np.meshgrid(_NODE, _NODE, indexing="ij"), -1).reshape(-1, 2)
    w = np.outer(_WEIGHT, _WEIGHT).ravel()
    out = []
    for a in range(0, len(eta), chunk):
        lam, mu = _points(eta[a : a + chunk], S[a : a + chunk], z)
        g = np.einsum("npij,p->nij", grids(lam, mu, s.rho, s.alpha), w)
        out.append(g.reshape(len(g), -1) @ MASKS.T)
    return np.concatenate(out)


def ranges(eta: np.ndarray, S: np.ndarray, s: MovingSettings, interval: float = 0.90, draws: int = 400, seed: int = 0):
    """(N, 4) low and high ends of the central range of each chance, from rating uncertainty alone."""
    z = np.random.default_rng(seed).standard_normal((draws, 2))
    q = [(1 - interval) / 2, 1 - (1 - interval) / 2]
    lo, hi = [], []
    for a in range(0, len(eta), 200):
        lam, mu = _points(eta[a : a + 200], S[a : a + 200], z)
        p = grids(lam, mu, s.rho, s.alpha).reshape(*lam.shape, -1) @ MASKS.T
        ends = np.quantile(p, q, axis=1)
        lo.append(ends[0])
        hi.append(ends[1])
    return np.concatenate(lo), np.concatenate(hi)
