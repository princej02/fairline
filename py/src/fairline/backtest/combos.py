"""The Line Lab combo test. Rules and pass mark: docs/line-lab-test.md."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import psycopg

from fairline.backtest import metrics as M
from fairline.core.config import Config
from fairline.edge import combos as C
from fairline.edge.devig import IncompleteMarket, Quote, Snapshot, devig
from fairline.models.football import market_grid as G
from fairline.models.football.implied import NoFit
from fairline.models.football.scores import score_matrix

CHOOSE = ["2019-20", "2020-21", "2021-22", "2022-23"]
TEST = ["2023-24", "2024-25", "2025-26"]
GRIDS = ("plain", "kl_plain", "kl_model")
MIN_GAIN, AVG_LIMIT, BAND_LIMIT, GAP_LIMIT, MAX_LEFT_OUT = 0.0005, 0.015, 0.03, 0.02, 0.05


@dataclass
class Match:
    event_id: int
    comp: str
    day: str
    hg: int
    ag: int
    p1x2: dict[str, float]
    over: float
    rates: tuple[float, float, float, int] | None
    rho: float


def load(conn: psycopg.Connection, config: Config, seasons: list[str]) -> list[Match]:
    rows = conn.execute(
        """
        SELECT e.id, c.code, (e.starts_at AT TIME ZONE 'Europe/London')::date::text, r.home_goals, r.away_goals,
               m.code, o.selection, o.price::float, o.ts
        FROM odds_snapshot o JOIN bookmaker b ON b.id = o.bookmaker_id JOIN market m ON m.id = o.market_id
        JOIN event e ON e.id = o.event_id JOIN season s ON s.id = e.season_id JOIN competition c ON c.id = s.competition_id
        JOIN football_result r ON r.event_id = e.id
        WHERE b.code = 'pinnacle' AND o.is_closing AND o.source = 'football_data_co_uk' AND s.label = ANY(%s)
          AND e.status = 'finished' AND (m.code = '1X2' OR (m.code = 'OU' AND m.line = 2.5))
        ORDER BY e.starts_at, e.id
        """,
        (seasons,),
    ).fetchall()
    quotes: dict[int, dict] = defaultdict(lambda: defaultdict(list))
    meta = {}
    for eid, comp, day, hg, ag, mk, sel, price, ts in rows:
        meta[eid] = (comp, day, hg, ag)
        quotes[eid][mk].append(Quote(sel, price, ts, "pinnacle"))
    ids = list(meta)
    rates = {
        r[0]: r[1:]
        for r in conn.execute(
            """
            SELECT DISTINCT ON (pr.event_id) pr.event_id, pr.lambda_home, pr.lambda_away, pr.rho, pr.max_goals
            FROM prediction_rate pr JOIN event e ON e.id = pr.event_id
            WHERE pr.event_id = ANY(%s) AND pr.as_of < e.starts_at ORDER BY pr.event_id, pr.as_of DESC
            """,
            (ids,),
        )
    }
    out = []
    for eid, (comp, day, hg, ag) in meta.items():
        try:
            a = devig(Snapshot.validate("1X2", quotes[eid]["1X2"]), config.settings.edge.devig_method)
            b = devig(Snapshot.validate("OU", quotes[eid]["OU"]), config.settings.edge.devig_method)
        except IncompleteMarket:
            continue
        if a.status != "ok" or b.status != "ok" or eid not in rates:
            continue
        # the match's own walk-forward rho is the league's latest fitted value before kickoff
        out.append(Match(eid, comp, day, hg, ag, a.probs, b.probs["over"], rates[eid], rates[eid][2]))
    return out


def grid(m: Match, kind: str) -> np.ndarray | None:
    try:
        if kind == "kl_model":
            g = G.project(score_matrix(*m.rates), m.p1x2, 2.5, m.over)
        else:
            g = G.plain(m.p1x2, 2.5, m.over, m.rho)
            if kind == "kl_plain":
                g = G.project(g.matrix, m.p1x2, 2.5, m.over)
    except NoFit:
        return None
    return g.matrix if g.max_gap <= GAP_LIMIT else None


def losses(m: Match, matrix: np.ndarray, family: str) -> tuple[float, float]:
    """(log loss of the grid, log loss of multiplying the legs) for the outcome that happened."""
    c = next(x for x in C.combos(matrix) if x.family == family and C.happened(family, x.result, x.other, m.hg, m.ag))
    return -float(np.log(c.p)), -float(np.log(c.p_independent))


def choose(matches: list[Match]) -> dict:
    fits = {k: [grid(m, k) for m in matches] for k in GRIDS}
    coverage = {k: sum(g is not None for g in v) / len(matches) for k, v in fits.items()}
    eligible = [k for k in GRIDS if coverage[k] >= 1 - MAX_LEFT_OUT]
    out: dict = {"coverage": coverage, "eligible": eligible, "picked": None, "vs_simplest": {}}
    if not eligible:
        return out
    rows = [i for i in range(len(matches)) if all(fits[k][i] is not None for k in eligible)]
    days = np.array([matches[i].day for i in rows])
    per = {k: np.array([np.mean([losses(matches[i], fits[k][i], f)[0] for f in C.FAMILIES]) for i in rows])
           for k in eligible}  # fmt: skip
    out |= {"matches": len(rows), "log_loss": {k: float(v.mean()) for k, v in per.items()}}
    base = picked = eligible[0]
    for k in eligible[1:]:
        est, lo, hi = M.cluster_bootstrap(per[k] - per[base], days)
        out["vs_simplest"][k] = (est, lo, hi)
        if est <= -MIN_GAIN and hi < 0 and (picked == base or per[k].mean() < per[picked].mean()):
            picked = k
    out["picked"] = picked
    return out


def test(matches: list[Match], kind: str) -> dict:
    fitted = [(m, g) for m in matches if (g := grid(m, kind)) is not None]
    share = 1 - len(fitted) / len(matches)
    out: dict = {"grid": kind, "matches": len(fitted), "left_out_share": share, "families": {}}
    days = np.array([m.day for m, _ in fitted])
    for fam in C.FAMILIES:
        ls = np.array([losses(m, g, fam) for m, g in fitted])
        est, lo, hi = M.cluster_bootstrap(ls[:, 0] - ls[:, 1], days)
        p, y, name = [], [], []
        for m, g in fitted:
            for c in C.combos(g):
                if c.family == fam:
                    p.append(c.p)
                    y.append(C.happened(fam, c.result, c.other, m.hg, m.ag))
                    name.append(f"{c.result}+{c.other}")
        p, y, name = np.array(p), np.array(y, float), np.array(name)
        avg = {n: (float(p[name == n].mean()), float(y[name == n].mean())) for n in sorted(set(name))}
        bands = [(float(p[b].mean()), float(y[b].mean()), len(b)) for b in np.array_split(np.argsort(p), 10)]
        checks = {
            "beats_independence": est < 0 and hi < 0,
            "right_on_average": all(abs(a - b) <= AVG_LIMIT for a, b in avg.values()),
            "right_at_every_level": all(abs(a - b) <= BAND_LIMIT for a, b, _ in bands),
            "enough_matches": share <= MAX_LEFT_OUT,
        }
        out["families"][fam] = {
            "vs_independent": (est, lo, hi), "averages": avg, "bands": bands, "checks": checks,
            "passed": all(checks.values()),
        }  # fmt: skip
    return out
