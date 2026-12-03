"""The ratings test in docs/ratings-test.md. Every model predicts the same matches at the same weekly cutoffs."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime

import numpy as np
import polars as pl
import psycopg

from fairline.backtest import metrics as M
from fairline.backtest.data import closing
from fairline.core.config import Config
from fairline.models.football import moving as MV
from fairline.models.football.data import load_matches
from fairline.models.football.walkforward import walk_forward

CHOOSING = ("2018-19", "2022-23")
TEST = ("2023-24", "2025-26")
END = datetime(2026, 7, 1, tzinfo=UTC)
SETTINGS = 80
MIN_GAIN = 0.0005
COLS = ["p_home", "p_draw", "p_away", "p_over"]


def load(conn: psycopg.Connection, config: Config) -> dict[str, pl.DataFrame]:
    pools = config.settings.models.dixon_coles.pools
    return {p: load_matches(conn, comps).filter(pl.col("starts_at") < END) for p, comps in pools.items()}


def _dc(args):
    matches, pool, comps, s, wf, start, end = args
    r = walk_forward(matches, pool, comps, s, wf, start=start, end=end).predictions
    return r.select(
        "event_id", "season", "starts_at", "as_of", "home_goals", "away_goals",
        "p_home", "p_draw", "p_away", pl.col("p_over25").alias("p_over"),
    )  # fmt: skip


def dixon_coles(data, config: Config, changes: list[dict], end: datetime) -> list[pl.DataFrame]:
    """Weekly walk-forward per settings change, all countries together. Cutoffs match the live backtest."""
    st = config.settings.models
    jobs = [
        (data[p], p, comps, st.dixon_coles.model_copy(update=c), st.walkforward, None, end)
        for c in changes
        for p, comps in st.dixon_coles.pools.items()
    ]
    with ProcessPoolExecutor(10) as ex:
        got = list(ex.map(_dc, jobs))
    n = len(st.dixon_coles.pools)
    return [
        pl.concat(got[i * n : (i + 1) * n]).filter(pl.col("home_goals").is_not_null()).sort("event_id")
        for i in range(len(changes))
    ]


def _moving(args):
    data, pools, s, as_ofs, delay, with_ranges = args
    ids, eta, S = [], [], []
    for pool, comps in pools.items():
        got = MV.run(data[pool], comps, s, as_ofs[pool], delay)
        for k, (e, c) in got.items():
            ids.append(k)
            eta.append(e)
            S.append(c)
    eta, S = np.array(eta), np.array(S)
    out = pl.DataFrame({"event_id": ids}).hstack(pl.DataFrame(MV.chances(eta, S, s), schema=COLS))
    if with_ranges:
        lo, hi = MV.ranges(eta, S, s)
        out = out.hstack(pl.DataFrame(lo, schema=[f"{c}_lo" for c in COLS]))
        out = out.hstack(pl.DataFrame(hi, schema=[f"{c}_hi" for c in COLS]))
    return out.sort("event_id")


def moving(data, config: Config, base: pl.DataFrame, settings: list, with_ranges: bool = False) -> list[pl.DataFrame]:
    dc = config.settings.models.dixon_coles
    as_ofs = {}
    for pool, df in data.items():
        b = base.filter(pl.col("event_id").is_in(df["event_id"].implode()))
        as_ofs[pool] = dict(zip(b["event_id"], b["as_of"], strict=True))
    jobs = [(data, dc.pools, s, as_ofs, dc.result_delay_hours, with_ranges) for s in settings]
    if len(jobs) == 1:
        return [_moving(jobs[0])]
    with ProcessPoolExecutor(10) as ex:
        return list(ex.map(_moving, jobs))


def losses(p: pl.DataFrame, base: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Per-match log loss on 1X2 and on over/under 2.5. `p` must hold exactly base's events, in order."""
    if p["event_id"].to_list() != base["event_id"].to_list():
        raise ValueError("models must predict the same matches")
    hg, ag = base["home_goals"].to_numpy(), base["away_goals"].to_numpy()
    q = p.select(COLS).to_numpy()
    res = np.where(hg > ag, 0, np.where(hg == ag, 1, 2))
    over = hg + ag > 2.5
    return M.log_loss(q[np.arange(len(q)), res]), M.log_loss(np.where(over, q[:, 3], 1 - q[:, 3]))


def random_settings(spread: bool, n: int = SETTINGS, seed: int = 0) -> list[MV.MovingSettings]:
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        out.append(
            MV.MovingSettings(
                team_sd=float(rng.uniform(0.15, 0.45)),
                tier_gap=float(rng.uniform(0.0, 0.35)),
                day_var=float(10 ** rng.uniform(-6, -4)),
                summer_var=float(10 ** rng.uniform(-3.5, -1.5)),
                summer_pull=float(rng.uniform(0.0, 0.4)),
                rho=float(rng.uniform(-0.12, 0.0)),
                alpha=float(rng.uniform(0.0, 0.12)) if spread else 0.0,
                use_uncertainty=spread,
            )
        )
    return out


def days(base: pl.DataFrame) -> np.ndarray:
    return base["starts_at"].dt.date().cast(pl.String).to_numpy()


def seasons(base: pl.DataFrame, span: tuple[str, str]) -> pl.DataFrame:
    return base.filter((pl.col("season") >= span[0]) & (pl.col("season") <= span[1])).sort("event_id")


def choose(data, config: Config) -> dict:
    """Uses the choosing seasons only: nothing after them is loaded into any model."""
    stop = datetime(2023, 7, 1, tzinfo=UTC)
    early = {p: d.filter(pl.col("starts_at") < stop) for p, d in data.items()}
    grid = [{"half_life_days": h, "prior_sd": sd} for h in (180, 365, 730) for sd in (0.2, 0.3, 0.45, 0.6)]
    everything = dixon_coles(early, config, [{}] + grid, stop)
    base = seasons(everything[0], CHOOSING)
    cl = days(base)
    keep = pl.col("event_id").is_in(base["event_id"].implode())

    def total(p):
        a, b = losses(p.filter(keep).sort("event_id"), base)
        return a + b

    out: dict = {"matches": base.height, "models": {}}
    cur = total(everything[0])
    best: dict[str, tuple] = {}
    scores = [total(p) for p in everything[1:]]
    i = int(np.argmin([x.mean() for x in scores]))
    best["dc_tuned"] = (grid[i], scores[i])
    for name, spread in (("moving_poisson", False), ("moving_spread", True)):
        ss = random_settings(spread)
        scores = [total(p) for p in moving(early, config, base, ss)]
        i = int(np.argmin([x.mean() for x in scores]))
        best[name] = (asdict(ss[i]), scores[i])
    out["models"]["current"] = {"score": float(cur.mean())}
    for k, (s, x) in best.items():
        out["models"][k] = {"settings": s, "score": float(x.mean())}

    pick = "dc_tuned"
    out["steps"] = []
    for name in ("moving_poisson", "moving_spread"):
        d = M.cluster_bootstrap(best[name][1] - best[pick][1], cl)
        ok = d[0] <= -MIN_GAIN and d[2] < 0
        out["steps"].append({"from": pick, "to": name, "diff": d, "moved": ok})
        if ok:
            pick = name
    out["picked"], out["settings"] = pick, best[pick][0]
    return out


def slope(p: np.ndarray, y: np.ndarray) -> float:
    """Logistic slope of y on the log-odds of p: 1 is right, below 1 is too sure of itself."""
    z = np.log(p / (1 - p))
    X = np.stack([np.ones_like(z), z], 1)
    b = np.array([0.0, 1.0])
    for _ in range(50):
        q = 1 / (1 + np.exp(-X @ b))
        step = np.linalg.solve(X.T @ (X * (q * (1 - q))[:, None]), X.T @ (y - q))
        b = b + step
        if np.abs(step).max() < 1e-10:
            break
    return float(b[1])


def extremes(p: np.ndarray, y: np.ndarray, share: float = 0.10) -> dict:
    order = np.argsort(p, kind="stable")
    n = int(round(len(p) * share))
    return {
        k: {"chance": float(p[ix].mean()), "actual": float(y[ix].mean())}
        for k, ix in (("lowest", order[:n]), ("highest", order[-n:]))
    }


def describe(p: pl.DataFrame, base: pl.DataFrame) -> dict:
    a, b = losses(p, base)
    over = (base["home_goals"] + base["away_goals"] > 2.5).to_numpy().astype(float)
    q = p["p_over"].to_numpy()
    return {"ll_1x2": float(a.mean()), "ll_ou": float(b.mean()), "slope": slope(q, over), "extremes": extremes(q, over)}


def test(conn: psycopg.Connection, data, config: Config, picked: str, settings: dict) -> dict:
    """Run once, on the test seasons."""
    runs = dixon_coles(data, config, [{}] + ([settings] if picked == "dc_tuned" else []), END)
    base = seasons(runs[0], TEST)
    keep = pl.col("event_id").is_in(base["event_id"].implode())
    if picked == "dc_tuned":
        new = runs[1].filter(keep).sort("event_id")
    else:
        new = moving(data, config, base, [MV.MovingSettings(**settings)], with_ranges=True)[0]
    cl = days(base)
    cur = base
    (a0, b0), (a1, b1) = losses(cur, base), losses(new, base)
    out = {
        "matches": base.height,
        "current": describe(cur, base),
        "new": describe(new, base),
        "diff_1x2": M.cluster_bootstrap(a1 - a0, cl),
        "diff_ou": M.cluster_bootstrap(b1 - b0, cl),
    }
    ex = out["new"]["extremes"]
    out["checks"] = {
        "1x2": out["diff_1x2"][2] < 0,
        "ou": out["diff_ou"][2] < 0,
        "extremes": all(abs(v["chance"] - v["actual"]) <= 0.04 for v in ex.values()),
        "slope": 0.85 <= out["new"]["slope"] <= 1.15,
    }
    out["passed"] = all(out["checks"].values())

    p_close, _ = closing(conn, base["event_id"].to_list(), config.settings.edge)
    keys = [("1X2", None, "home"), ("1X2", None, "draw"), ("1X2", None, "away"), ("OU", 2.5, "over")]
    close = np.array([[p_close.get((e, *k), np.nan) for k in keys] for e in base["event_id"]])
    has = ~np.isnan(close).any(1)
    out["with_close"] = int(has.sum())
    sub, sub_new = base.filter(has), new.filter(has)
    c = close[has]
    cp = pl.DataFrame({"event_id": sub["event_id"]}).hstack(pl.DataFrame(c, schema=COLS))
    la, lb = losses(cp, sub)
    na, nb = losses(sub_new, sub)
    out["vs_close"] = {
        "1x2": M.cluster_bootstrap(na - la, cl[has]),
        "ou": M.cluster_bootstrap(nb - lb, cl[has]),
    }
    if f"{COLS[0]}_lo" in new.columns:
        lo = sub_new.select([f"{x}_lo" for x in COLS]).to_numpy()
        hi = sub_new.select([f"{x}_hi" for x in COLS]).to_numpy()
        inside = (c >= lo) & (c <= hi)
        cover = {"1x2": float(inside[:, :3].mean()), "ou": float(inside[:, 3].mean())}
        out["ranges"] = {
            "inside": cover,
            "width": {"1x2": float((hi - lo)[:, :3].mean()), "ou": float((hi - lo)[:, 3].mean())},
            "passed": all(0.85 <= v <= 0.95 for v in cover.values()),
        }
    return out
