# Optimizer test

## Rules (written 2026-12-02, before any result was computed)

**Question:** should the optimizer replace today's stake sizing?

- **Bets:** exactly the P1.4 `reference` picks (four countries, 2017-18 to 2025-26, decided 2 hours
  before kickoff). Every method gets the same picks; only the stakes differ. A stake may be 0.
- **Stakes** use a bankroll of £1,000 that never changes, so rounding works as it does in the app.
- **Methods:**
  1. `today`: quarter Kelly on the sharp chance, then caps that shrink every stake in a group equally.
  2. `optimizer`: the whole slate sized together, on the cautious chance (the lowest of the devig
     methods), rounded down to £1. **This is the one being judged.**
  3. For information only: `optimizer_plain` (sharp chance, no rounding, so only the caps are handled
     differently) and `today_rounded`.

**Pass mark.** `optimizer` replaces `today` only if all three hold:
1. **Better closing value per £1 staked.** Its stake-weighted CLV is higher, and the 95% range of the
   difference (matchday bootstrap, 2,000 resamples) is above 0.
2. **No worse profit per £1 staked.** Its stake-weighted ROI is not lower.
3. **No worse drawdown per £1 staked.** Largest fall in running profit / average stake per matchday is not higher.

Why per £1: these bets lost money over these seasons, so staking less always looks better in total.

**Limits:** the P1.4 seasons have been used before, so this compares sizing and is not evidence of
profit. It has no Bet Builder prices, so it cannot test choosing a combo over a single.

If it fails, today's sizing stays. Rounding down to £1 and the caps are safety rules, not
predictions, so they do not depend on this test.

## Change of solver (2026-12-02, before any result was seen)

`cvxpy` failed to solve 15 ordinary slates, some with one bet, even after scaling. The optimizer now
uses an exact bisection with the same formula and caps, checked against SciPy. Nothing else changed.

## Results (2026-12-02): failed, so today's sizing stays

Run once: 777 bets on 527 matchdays, all with a closing price.

| Method | Staked | Bets staked | CLV per £1 | ROI per £1 | Drawdown per £1 |
|---|---|---|---|---|---|
| `today` | £5,701 | 777 | +2.55% | -0.19% | 33.5 |
| `optimizer` | £4,638 | 763 | +3.15% | -1.16% | 40.4 |
| `today_rounded` | £5,344 | 777 | +2.56% | -0.13% | 35.8 |
| `optimizer_plain` | £5,701 | 777 | +2.55% | -0.19% | 33.5 |

| Check | Result |
|---|---|
| CLV per £1 | **Passed:** +0.60 points (95% range +0.29 to +0.96) |
| ROI per £1 | **Failed:** 0.98 points lower (95% range -4.1 to +2.2, so it may be luck) |
| Drawdown per £1 | **Failed:** 40.4 against 33.5 |

- The 10% slate cap was never reached, so sizing a slate together changed nothing: `optimizer_plain`
  equals `today`.
- All of `optimizer`'s difference comes from the cautious chance and rounding. The better CLV is a
  real finding, but the pass mark was all three checks.
