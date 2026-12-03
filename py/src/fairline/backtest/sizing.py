"""The optimizer test in docs/optimizer-test.md: same bets, different stakes."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import psycopg

from fairline.backtest import metrics as M
from fairline.backtest.data import outcome
from fairline.backtest.engine import STRATEGIES, load_season
from fairline.core.config import Config, season_range
from fairline.edge.board import Pick, select
from fairline.edge.kelly import binary_outcome, full_kelly, size
from fairline.edge.optimize import Bet, round_down, solve

BANKROLL = 1000.0
STEP = 1.0


def load(conn: psycopg.Connection, config: Config, pools: list[str], first: str, last: str, offset_hours: float = 2.0):
    """[(pick, won, closing value or None)] for the reference strategy."""
    s = config.settings.edge
    strat = next(x for x in STRATEGIES if x.name == "reference")
    out: list[tuple[Pick, bool, float | None]] = []
    for pool in pools:
        for season in season_range(first, last):
            sd = load_season(conn, config, pool, season, offset_hours)
            for pk in select(sd.candidates, s, prob_of=lambda c: strat.prob_of(c, 0.0), keep=strat.keep):
                c = pk.candidate
                m = sd.meta[c.event_id]
                won = outcome(c.market, c.selection, c.line, m["home_goals"], m["away_goals"])
                pc = sd.p_close.get((c.event_id, c.market, c.line, c.selection))
                out.append((pk, won, None if pc is None else c.effective_price * pc - 1))
    return out


def stakes(rows, config: Config) -> dict[str, np.ndarray]:
    """Money staked per bet by each method."""
    s = config.settings.edge
    caps = (s.kelly_fraction, s.max_stake_pct, s.max_match_exposure_pct, s.max_slate_exposure_pct)
    today = size(
        [
            (str(i), pk.candidate.event_id, pk.candidate.slate, full_kelly(binary_outcome(pk.p), pk.candidate.effective_price))
            for i, (pk, _, _) in enumerate(rows)
        ],
        *caps,
    )  # fmt: skip
    slates: dict[str, list[int]] = defaultdict(list)
    for i, (pk, _, _) in enumerate(rows):
        slates[pk.candidate.slate].append(i)

    def optimise(prob_of) -> np.ndarray:
        f = np.zeros(len(rows))
        for ix in slates.values():
            bets = [
                Bet(str(i), rows[i][0].candidate.event_id, prob_of(rows[i][0]), rows[i][0].candidate.effective_price)
                for i in ix
            ]
            got = solve(bets, *caps)
            f[ix] = [got[str(i)] for i in ix]
        return f

    def rounded(f) -> np.ndarray:
        return np.array([round_down(x, BANKROLL, STEP) for x in f])

    t = np.array([x.stake for x in today])
    return {
        "today": t * BANKROLL,
        "optimizer": rounded(optimise(lambda pk: pk.candidate.p_ref_conservative)),
        "optimizer_plain": optimise(lambda pk: pk.p) * BANKROLL,
        "today_rounded": rounded(t),
    }


def weighted_difference(v, wa, wb, clusters, n_boot: int = 2000, seed: int = 0):
    """Stake-weighted mean of v under wa minus under wb, with a matchday bootstrap 95% range."""
    uniq, inv = np.unique(clusters, return_inverse=True)
    sums = [np.bincount(inv, x, len(uniq)) for x in (wa * v, wa, wb * v, wb)]
    if sums[1].sum() <= 0 or sums[3].sum() <= 0:
        raise ValueError("a method staked nothing")
    idx = np.random.default_rng(seed).integers(0, len(uniq), size=(n_boot, len(uniq)))
    a, b, c, d = (x[idx].sum(1) for x in sums)
    boots = a / np.maximum(b, M.EPS) - c / np.maximum(d, M.EPS)
    return (sums[0].sum() / sums[1].sum() - sums[2].sum() / sums[3].sum(), *np.quantile(boots, [0.025, 0.975]))


def drawdown(stake, flat_pnl, slates) -> float:
    """Largest fall in running profit, divided by the average stake per matchday."""
    uniq, inv = np.unique(slates, return_inverse=True)
    path = np.concatenate([[0.0], np.cumsum(np.bincount(inv, stake * flat_pnl, len(uniq)))])
    fall = (np.maximum.accumulate(path) - path).max()
    return float(fall / (stake.sum() / len(uniq)))


def test(rows, config: Config) -> dict:
    won = np.array([r[1] for r in rows])
    price = np.array([r[0].candidate.effective_price for r in rows])
    flat = np.where(won, price - 1, -1.0)
    slates = np.array([r[0].candidate.slate for r in rows])
    has = np.array([r[2] is not None for r in rows])
    clv = np.array([r[2] if r[2] is not None else 0.0 for r in rows])
    by = stakes(rows, config)
    out: dict = {"bets": len(rows), "no_close": int((~has).sum()), "methods": {}}
    for name, st in by.items():
        out["methods"][name] = {
            "staked_bets": int((st > 0).sum()),
            "total_staked": float(st.sum()),
            "clv": float((st * clv)[has].sum() / st[has].sum()),
            "roi": float((st * flat).sum() / st.sum()),
            "drawdown": drawdown(st, flat, slates),
            "profit": float((st * flat).sum()),
        }
    t = by["today"]
    for name, st in by.items():
        if name != "today":
            m = out["methods"][name]
            m["clv_diff"] = weighted_difference(clv[has], st[has], t[has], slates[has])
            m["roi_diff"] = weighted_difference(flat, st, t, slates)
    o, d = out["methods"]["optimizer"], out["methods"]["today"]
    out["checks"] = {
        "clv": bool(o["clv_diff"][0] > 0 and o["clv_diff"][1] > 0),
        "roi": bool(o["roi"] >= d["roi"]),
        "drawdown": bool(o["drawdown"] <= d["drawdown"]),
    }
    out["passed"] = all(out["checks"].values())
    out["capped_matchdays"] = len(
        {k for k, x in zip(slates, t, strict=True) if t[slates == k].sum() > 0.0999 * BANKROLL}
    )
    out["matchdays"] = len(set(slates))
    return out
