# Line Lab combo test

## Rules (written 2026-12-02, before any result was computed)

**Question:** are the Result + O/U 2.5 and Result + BTTS chances good enough to stop calling them experimental?

- **Data:** matches with Pinnacle's closing 1X2 and O/U 2.5 (football-data.co.uk) and a full-time score.
- **Choosing seasons:** 2019-20 to 2022-23. They pick the grid.
- **Test seasons:** 2023-24 to 2025-26. Run once, on the chosen grid only.
- **Three grids:**
  1. `plain`: Dixon-Coles grid fitted to Pinnacle (the existing `implied_totals` fit).
  2. `kl_plain`: grid 1 moved as little as possible to match Pinnacle exactly.
  3. `kl_model`: our walk-forward model's grid moved as little as possible to match Pinnacle exactly.
- rho for grid 1 is the league's latest fitted value before kickoff.
- **Picking the grid:** use `plain` unless another grid's log loss, averaged over the two combo
  types, is better by at least 0.0005 per match and the 95% range of the difference is below 0.
  If both qualify, use the one with the lower log loss. All grids use the same matches.

**Pass mark.** Each combo type must pass all three on the test seasons:
1. **Beats independence.** Log loss over the six outcomes is below that of multiplying the two
   chances, and the 95% range of the difference (matchday bootstrap) is below 0.
2. **Right on average.** For each of the six combos, average chance and actual rate differ by at most 0.015.
3. **Right at every level.** Sort all predictions of that type into ten equal-sized bands. In each,
   average chance and actual rate differ by at most 0.03.

Matches where a grid cannot be fitted, or misses Pinnacle's prices by more than 0.02, are left out
and counted. If more than 5% of test matches are left out, the type fails.

**Limit:** history only has the 2.5 line, so this says nothing about grids fitted to 2.25, 3 and other lines.

## Rule change (2026-12-02, after the choosing seasons, before the test seasons were run)

First run on the choosing seasons: `plain` had the best log loss (1.63782; `kl_plain` 1.63795,
`kl_model` 1.63937), so it was picked. But 3,091 of 12,354 matches (25%) were left out, because
`plain` missed Pinnacle by more than 0.02, mostly by giving draws too small a chance. It could not
meet the 5% limit, and the comparison ignored the matches where it was worst.

New rule: a grid must fit at least 95% of the choosing matches to be picked. Grids that do are
compared on every match they all fit, with the simplest one (`plain`, then `kl_plain`, then
`kl_model`) as the one to beat. Everything else, including the pass mark, is unchanged.

## Results (2026-12-02)

**Choosing seasons:** `plain` fit only 75.0% of matches, so it was not eligible. `kl_plain` fit 99.98%
and beat `kl_model` (log loss 1.65266 against 1.65435, 95% range of the difference +0.0011 to +0.0023).
Picked: `kl_plain`.

**Test seasons:** run once, 7,376 matches, none left out. **Both types passed all checks.**

| Type | Log loss against multiplying the legs (95% range) | Largest average miss | Largest band miss |
|---|---|---|---|
| Result + O/U 2.5 | -0.040 (-0.046 to -0.033) | 0.0096 (draw + under) | 0.0085 |
| Result + BTTS | -0.030 (-0.034 to -0.025) | 0.0089 (draw + BTTS no) | 0.0062 |

Chance against actual rate:

| Combo | Chance | Actual | Combo | Chance | Actual |
|---|---|---|---|---|---|
| Home + over | 27.0% | 26.5% | Home + BTTS yes | 19.8% | 20.3% |
| Home + under | 17.1% | 17.4% | Home + BTTS no | 24.3% | 23.6% |
| Draw + over | 6.2% | 7.1% | Draw + BTTS yes | 18.1% | 19.0% |
| Draw + under | 19.8% | 18.8% | Draw + BTTS no | 7.8% | 7.0% |
| Away + over | 17.6% | 18.2% | Away + BTTS yes | 14.1% | 14.5% |
| Away + under | 12.3% | 12.0% | Away + BTTS no | 15.8% | 15.7% |

**Stricter than the pass mark:** draw combos stay experimental. Their misses are small in points but
large in proportion: draw + BTTS no is 13% too high, which is more than the 10% safety margin.
Combos from any line other than 2.5 also stay experimental, because history could not test them.
The test used closing prices; earlier prices are less sharp.
