# P3.1 Extra odds checks: the rule, fixed before any results

Written on 2026-12-05, before the first extra check. Changing any number below starts a new rule
(its fingerprint changes) and its results are counted apart.

## The rule

The normal schedule checks each league at T-24h, T-2h15 and T-20m (the close). An **extra check**
polls a league once more, about an hour before a kickoff, only when the last prices it saw for one of
that kickoff's matches came close to a suggestion.

A league gets an extra check at a tick when all of these hold:

1. A match in that league kicks off between `close_window_minutes` (20) and
   `extra_check_minutes` (60) minutes from now.
2. The league has not been polled since that match's T-60m point.
3. That match has no paper pick yet (Line Lab hasn't already suggested it).
4. On the match's latest prices, a bettable book's price, devigged against the sharp price, has value
   of at least `min_ev - extra_near_gap` (3% - 1.5% = +1.5%), using Line Lab's own selection rules
   (price at most `max_odds`, book has a margin, not the reference book itself).
5. Budget: extra checks this month + this one stay within `extra_monthly_credits` (80), and the
   normal budget check for a window poll allows it (monthly cap, reserve, pace, room left for closes).

Each extra poll is logged as kind `extra`, with the rule fingerprint and the matches that triggered it.

## The measure

New paper picks per credit, by kind of check (window, extra, close). A paper pick belongs to the check
whose prices it was saved from. Paper picks are one per match, so a pick from an extra check is a
match the normal schedule had not produced.

Extra checks are judged worth keeping if, after at least 30 extra checks (60 credits), they give
**more new paper picks per credit than the window checks** over the same period. If not, set
`extra_monthly_credits = 0`.

Caveat: picks per credit says nothing about whether the picks beat the close. That is the paper
evidence test's job, and extra-check picks feed it like any other paper pick.
