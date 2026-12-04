"""Size a whole slate together.

`solve` failed its test (docs/optimizer-test.md), so the app does not use it: stakes still come from
`kelly.size`. The app uses `round_down` and `choose`.

Maximise sum_i [ p_i ln(1 + b_i f_i/k) + (1 - p_i) ln(1 - f_i/k) ],  b = price - 1, k = Kelly fraction,
subject to f_i <= bet cap, each match's total <= match cap, the total <= slate cap - open stakes.

With no cap binding, the answer is exactly k x full Kelly. When one binds, money goes to the bets that
gain most from it, where `kelly.size` shrinks every bet by the same factor. Adding up single-bet growth
treats bets as independent and ignores their cross terms, which are tiny while a slate is at most 10%.
Bets on one match are not independent, so only one per match is allowed. That makes the match cap a
second bet cap, and leaves one shared limit (the slate), solved exactly by bisection on its price.
cvxpy was tried first and failed to solve some ordinary one-bet slates.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from fairline.core.config import EdgeSettings


@dataclass(frozen=True)
class Bet:
    key: str
    event_id: int
    p: float  # cautious chance
    price: float  # effective


def solve(
    bets: list[Bet],
    kelly_fraction: float,
    max_stake: float,
    max_match: float,
    max_slate: float,
    open_total: float = 0.0,
    open_by_event: dict[int, float] | None = None,
) -> dict[str, float]:
    """Stake per bet as a fraction of the bankroll, never above a cap. Bets with no edge get 0."""
    if len({b.key for b in bets}) != len(bets):
        raise ValueError("duplicate bet keys")
    if len({b.event_id for b in bets}) != len(bets):
        raise ValueError("one bet per match")
    out = {b.key: 0.0 for b in bets}
    room = max_slate - open_total
    opened = open_by_event or {}
    match_room = {b.event_id: max_match - opened.get(b.event_id, 0.0) for b in bets}
    live = [b for b in bets if 0 < b.p < 1 and b.price > 1 and b.p * b.price > 1 and match_room[b.event_id] > 0]
    if not live or room <= 0:
        return out

    p = np.array([b.p for b in live])
    odds = np.array([b.price - 1 for b in live])
    cap = np.array([min(max_stake, match_room[b.event_id]) for b in live]) / kelly_fraction

    def at(need: float) -> np.ndarray:
        """Stakes (f/k) where one more unit adds exactly `need` growth, inside each bet's own cap."""
        # p*o/(1+o*x) - (1-p)/(1-x) = need, rearranged to A x^2 + B x + C = 0; growth is concave so the
        # smaller root is the one below x = 1.
        A = need * odds
        B = need * (1 - odds) - odds
        C = p * odds - (1 - p) - need
        root = 2 * C / (-B + np.sqrt(np.maximum(B * B - 4 * A * C, 0.0)))
        return np.clip(root, 0.0, cap)

    x = at(0.0)
    limit = room / kelly_fraction
    if x.sum() > limit:
        lo, hi = 0.0, float((p * odds - (1 - p)).max())  # at hi every stake is 0
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if at(mid).sum() > limit else (lo, mid)
        x = at(hi)
    out.update({b.key: float(v * kelly_fraction) for b, v in zip(live, x, strict=True)})
    return out


def round_down(stake: float, bankroll: float, step: float) -> float:
    """Amount of money, rounded down to a whole step. Rounding down can never break a cap."""
    if step <= 0:
        raise ValueError("step must be above 0")
    # the nudge lets a stake that is really £20 but stored as 19.9999999 stay £20
    return math.floor(stake * bankroll / step + 1e-6) * step


def growth(p: float, price: float, kelly_fraction: float, cap: float) -> float:
    """Best achievable single-bet growth under a cap: how a match's options are compared."""
    b = price - 1
    if b <= 0 or not 0 < p < 1 or p * price <= 1 or cap <= 0:
        return 0.0
    x = min((p * price - 1) / b, cap / kelly_fraction)
    return p * math.log1p(b * x) + (1 - p) * math.log1p(-x)


def choose(options: list[Bet], s: EdgeSettings, open_by_event: dict[int, float] | None = None) -> list[Bet]:
    """At most one bet per match: the option with the most growth on its cautious chance."""
    opened = open_by_event or {}
    best: dict[int, tuple[float, Bet]] = {}
    for o in options:
        cap = min(s.max_stake_pct, s.max_match_exposure_pct - opened.get(o.event_id, 0.0))
        g = growth(o.p, o.price, s.kelly_fraction, cap)
        if g > 0 and (o.event_id not in best or g > best[o.event_id][0]):
            best[o.event_id] = (g, o)
    return [b for _, b in best.values()]
