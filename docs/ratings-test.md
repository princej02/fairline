# Ratings test (P2.3a)

## Rules (written 2026-12-03, before any new model was built or measured)

**Question:** should a new model replace Dixon-Coles for our own chances?

- **Matches:** all four countries, both tiers. Every model predicts the same matches, once a week,
  from results known at that moment. Kickoff + 2 hours must have passed for a result to count.
- **Seasons:** up to 2017-18 only warm up the ratings. **Choosing:** 2018-19 to 2022-23.
  **Test:** 2023-24 to 2025-26, run once, on one chosen model.
- **Score:** log loss on 1X2 plus log loss on over/under 2.5, per match. Lower is better.

| Model, simplest first | What it is |
|---|---|
| `current` | Dixon-Coles as it runs today. The one to beat |
| `dc_tuned` | The same, with a different half-life and shrinkage. 12 combinations |
| `moving_poisson` | Ratings that move after every match and each summer. Poisson goals |
| `moving_spread` | The same, plus extra spread in goals and uncertainty in the ratings |

**Choosing:** each moving model gets 80 random settings (seed 0) and keeps its best. Then start from `dc_tuned`
and move down the list only if the next model's score is better by at least 0.0005 and the 95% range of the
difference (matchday bootstrap) is below 0.

**Pass mark for the chances** (test seasons, against `current`). All of:
1. **1X2** log loss is lower, with the 95% range of the difference below 0.
2. **O/U 2.5** log loss is lower, with the 95% range below 0.
3. **O/U extremes.** In the 10% of matches with the lowest over chance, and the 10% with the highest,
   average chance and actual rate differ by at most 0.04.
4. **O/U slope.** Fitting actual overs on the log-odds of the over chance gives a slope from 0.85 to 1.15.
   Below 1 means too sure of itself.

**Pass mark for the 90% ranges**, judged separately: the Pinnacle closing chance is inside the range
85% to 95% of the time, for 1X2 and for O/U. Closing chances stand in for the true chance, which
nobody can see.

If the chances fail, Dixon-Coles stays. If only the ranges fail, the new ranges are not used.

**Limits:** P1.4 already looked at Dixon-Coles over these seasons, and that is how its faults were found.
The new models have not seen the test seasons. Beating Dixon-Coles is not the same as beating
Pinnacle, and passing does not change which bets are suggested: those come from sharp prices.

## Choosing seasons (15,529 matches, lower score is better)

| Model | Score | Best settings |
|---|---|---|
| `current` | 1.71350 | half-life 180 days, shrinkage 0.6 |
| `dc_tuned` | 1.70805 | half-life 365 days, shrinkage 0.3 |
| `moving_poisson` | 1.70660 | see below |
| `moving_spread` | 1.70679 | extra spread 0.061 |

- `moving_poisson` beat `dc_tuned` by 0.0014 (95% range 0.0002 to 0.0028), so it was **picked**.
- `moving_spread` was no better than `moving_poisson`, so it was not picked.
- Picked settings: team_sd 0.17023, tier_gap 0.27064, day_var 4.3899e-05, summer_var 0.00198,
  summer_pull 0.11763, rho -0.08675, alpha 0, no averaging over rating uncertainty.

## Results (2026-12-03): failed, so Dixon-Coles stays

Run once on the test seasons: 9,066 matches, 8,853 with a closing price.

| Check | `current` | `moving_poisson` | Result |
|---|---|---|---|
| 1X2 log loss | 1.0235 | 1.0209 | **Passed:** -0.0026 (95% range -0.0043 to -0.0010) |
| O/U log loss | 0.6863 | 0.6819 | **Passed:** -0.0044 (95% range -0.0059 to -0.0030) |
| Lowest 10% of over chances | 30.4% predicted, 42.8% actual | 33.4% predicted, 41.3% actual | **Failed:** off by 0.079, limit 0.04 |
| Highest 10% of over chances | 70.7% predicted, 65.4% actual | 69.8% predicted, 68.4% actual | Passed: off by 0.014 |
| O/U slope | 0.61 | 0.72 | **Failed:** needs 0.85 to 1.15 |

**90% ranges: failed.** The closing chance was inside 93.5% of the time on 1X2 (allowed), but 98.3% on
O/U (too wide; limit 95%).

- The new model is better than `current` on every line above, but still too sure of itself on goals.
- It is still well behind Pinnacle's close: log loss higher by 0.0197 on 1X2 (95% range 0.0161 to
  0.0234) and 0.0118 on O/U (0.0091 to 0.0146).
- The test seasons have now been used. Another try needs new unseen seasons or a different pass plan.
- Nothing in the app uses the new model.
