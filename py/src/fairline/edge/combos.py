"""Same-match two-leg combos: Result + O/U 2.5 and Result + BTTS, from one score grid."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from fairline.edge.acca import Leg, leg_mask

FAMILIES = {
    "result_ou": [("OU", s, 2.5) for s in ("over", "under")],
    "result_btts": [("BTTS", s, None) for s in ("yes", "no")],
}
RESULTS = ("home", "draw", "away")


@dataclass(frozen=True)
class Combo:
    family: str
    result: str
    other: str  # over | under | yes | no
    p: float  # exact, from the grid
    p_independent: float  # the two chances multiplied

    @property
    def break_even(self) -> float:
        return 1 / self.p

    def min_price(self, margin: float) -> float:
        return self.break_even * (1 + margin)


def masks(g: int) -> dict[tuple[str, str, str], tuple[np.ndarray, np.ndarray]]:
    out = {}
    for fam, others in FAMILIES.items():
        for r in RESULTS:
            a = leg_mask(Leg(0, "1X2", r, 0.0, 0.0), g)
            for market, sel, line in others:
                out[(fam, r, sel)] = (a, leg_mask(Leg(0, market, sel, 0.0, 0.0, line=line), g))
    return out


def combos(matrix: np.ndarray) -> list[Combo]:
    out = []
    for (fam, r, sel), (a, b) in masks(matrix.shape[0]).items():
        p = float(matrix[a & b].sum())
        if p > 0:
            out.append(Combo(fam, r, sel, p, float(matrix[a].sum() * matrix[b].sum())))
    return out


def happened(family: str, result: str, other: str, hg: int, ag: int) -> bool:
    won = {"home": hg > ag, "draw": hg == ag, "away": hg < ag}[result]
    if family == "result_ou":
        return won and (hg + ag > 2.5) == (other == "over")
    return won and (hg >= 1 and ag >= 1) == (other == "yes")
