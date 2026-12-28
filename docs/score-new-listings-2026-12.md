# Recently listed holdings (health score v1.1.0 and the Risk Report)

## The problem

The score measures the account on days when every holding has a price. A holding listed 100 to
250 trading days ago therefore cut the whole account's history to its own. A market fall from
before the listing dropped out of the score, however small the holding was. Under 100 days the
holding was left out instead, so on its hundredth day the score jumped although nobody had
traded.

## The rule

* A holding counts once it has 30 trading days of its own.
* On the days before it was listed, the holdings that already traded stand in for it. Their
  moves are scaled so that they swing as much as the whole mix has on the days all of them traded.
* That needs the others to be at least half of the holdings' value, and a scaling of at most 3.
  Otherwise the history starts with the listing, as before. Cash keeps its own weight and never
  stands in for a stock.
* Data quality counts each holding's own days, averaged by value. Filled-in days do not count.
* A series that starts up to 7 days after the others is not a listing.

The code is `_before_listing` in `libs/mindmarket_core/portfolio_scoring.py`.

## What it changes

Accounts without a recent listing: nothing. 3,000 made-up accounts (some with missing days,
missing holdings or short histories) gave identical figures under the old and the new engine.

Accounts with one: made-up accounts with real prices and a full year for every holding were
scored, then the early history of one holding was hidden. The distance from the full-year score:

| Holding listed 30 or more days ago | Mean error, old | new | More than 50 points off, old | new |
| --- | --- | --- | --- | --- |
| Year to 2026-12-24 (2,380 accounts) | 81 | 36 | 50% | 22% |
| Year to 2025-12-26, with a 19% market fall (2,378) | 99 | 40 | 58% | 27% |

In the second year the old rule scored these accounts 76 points too high on average, the new one 12
too low.

It stays an estimate. It is weakest where the new holding is most of the account (mean error
92 to 117 points), and it does nothing for a holding under 30 days old, which is still left out
and named.

## Versions

* `SCORE_VERSION` is `mindmarket-score-v1.1.0`. An older score that used the whole year for every
  holding would come out the same, so it stays comparable (`is_comparable`). For the others, "what
  changed" and the digest say the calculation changed and give no difference.
* What-if comparisons use the same rule, with the same days on every side. Comparisons saved
  before this keep their figures; their review says the calculation changed.
* When a side of a what-if is mostly the new holding, nothing can stand in for it, so every side
  starts at the listing. The page now says which of the two happened, holding by holding
  (`snapshot.stood_in_for`).

## The Risk Report

It looks back two years, and used only the days on which every holding had a price. One recent
listing therefore cut every figure in it, for every holding. Now each figure uses the most it can:

| Figure | Days used |
| --- | --- |
| The account: worst fall, average return, 1-day losses, volatility chart, factor betas | The rule above |
| One holding: beta, factor betas, stress loss | That holding's own days |
| A pair: correlation | The days both traded, at least 30 |
| 21-day losses, recent volatility, share of risk | The days all traded, which they weigh towards the last few weeks; the average return in them is the account's |

* A holding under 30 trading days is named, and the others stand in for it. Before, it was either
  left out without a word (under 20 days) or cut the whole report to its few days. In the stress
  test it is assumed to move with the market, and the report says so.
* A holding without usable prices is counted as cash, as before, and the report now says so.
* If no holding has 30 days, there is no report but a sentence that says why.
* "Benchmark data was unavailable" appears only when it was. Too few days for a beta is a
  different note. The short-history note counts the account's days, not the calendar's.

Checked with 910 made-up accounts on real prices, against the same account with two full years.
Mean error with a holding listed 22 or more days ago:

| | Before | Now |
| --- | --- | --- |
| Worst fall | 32% | 9% |
| 21-day loss (VaR) | 19% | 5% |
| Stress test | 13% | 6% |
| Beta of one holding | 0.25 | 0.04 |
| Correlation of a pair | 0.12 | 0.03 |
| Account beta: not shown | 33% of accounts | 0.5% |
| Recent volatility | 2.3% | 2.8% |

Recent volatility is a little worse between 20 and 30 days, when the holding is now stood in for.
Where the new holding is over half of the account the gain is small: worst fall 42% to 35%, 21-day
loss 23% either way, recent volatility 3% to 10%, account beta 0.24 to 0.33.

100 accounts without a recent listing, and 100 with a holding that has no prices, came out
identical in every figure. With a few missing days in one holding, betas and correlations move by
0.01 or less in most accounts (0.10 at most) and the stress test by about 0.1% (2% at most),
because a gap in one holding no longer removes that day from the others. The rest is identical.

Not changed: the efficient frontier, the factor-stress and model-accuracy tools, backtests, and
Copilot's "reduce a holding" comparison, which still refuses an account with a recent listing.

## Rollback

Deploy the previous images, backend and frontend together. No migration, flag or secret changed.
Scores recorded under v1.1.0 would then not be compared with v1.0.0 ones.
