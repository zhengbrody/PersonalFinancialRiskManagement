# Recently listed holdings in the health score (score v1.1.0)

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
* Not changed here: the Risk Report, stress tests and backtests, and Copilot's "reduce a holding"
  comparison, which still refuses an account with a recent listing.

## Rollback

Deploy the previous images. No migration, flag or secret changed. Scores recorded under v1.1.0
would then not be compared with v1.0.0 ones.
