# Beta stands next to the Health Score (2026-12-26)

**No account's Health Score changed.** What changed is that a signed-in account now has a
beta, and that the public methodology page says what the score really uses.

## What was wrong

The page said Risk Match was 65% volatility and 35% beta. The engine had that rule, but
only used it when it was given market returns, and no signed-in path ever gave it any.
Every saved score has therefore been 100% volatility, and `beta_to_benchmark` was always
empty for real accounts. Everything that waits for a beta stayed silent, and tests did not
notice because their made-up accounts had one.

## What we decided, and why

Scoring beta would have moved most scores. On 3,000 made-up accounts with real prices, 39%
kept their score and 7% changed band. The direction was often wrong: 42% of the accounts
that swing more than their target gained over 10 points, and 72% of those with a beta well
below target lost more than 10, that is, for following the market too little.

So the score keeps the rule it has always run on, and beta is measured and shown beside it.

* `portfolio_scoring.py`: Risk Match uses volatility only. `benchmark_returns` affects
  `beta_to_benchmark` and nothing else. The constant 0.95 in the data quality stays,
  because every saved score has it and removing it would move accounts with thin data.
* `SCORE_VERSION` is unchanged, on purpose. A new version would stop "what changed" and the
  digest from comparing with earlier scores that used the same rule. The changelog on the
  page carries a dated correction instead.
* Copilot comparisons saved before this change keep their figures, but their review will say
  the calculation changed and give no total. They store a hash of the engine's source, so
  this happens after any edit to those files. Plans saved in Analyze are not affected.
* The signed-out sample on `/score` is the one place that did use beta. Its figure moves a
  little. It is made up, labelled so, and never saved.

## The two betas

| Where | Covers | Leaves out |
|---|---|---|
| Score, Copilot, share card | stocks, funds, coins, cash, the loan | options |
| Risk report (factor table, dimensions) | stocks, funds, coins, options by their delta | cash, the loan |

They can differ for one account (0.90 and 1.12 in our sample account with 20% cash), so
each sentence says which one it is. The report no longer ranks its beta against the saved
history, which holds the other one.

## What starts to work for real accounts

* The figure itself in "All score details", with what it covers.
* The diagnosis line for an account that moves more than the market (beta 1.20 or more).
* The Copilot insight for such an account when our market model reads volatile or stressed.
  It used to need 1.0, which an index fund meets; it now uses the diagnosis limit.
* Copilot's answers about beta. It no longer compares beta with a "market-neutral" band:
  such rows count against an answer's coverage, and one more would have lowered the
  confidence of answers for accounts with a loan.
* The "−20% market" band on a share card. An account with options gets "Unavailable".

A beta needs 60 shared trading days, as in the report. If SPY cannot be fetched the score is
still returned, without a beta, and the next request tries again (Copilot's after a minute).

## Checks

* 1,500 made-up accounts with real prices, half of them with thin data, scored by the code
  before and after: overall score, dimensions, reasons and data quality are identical.
* Six of those shapes are pinned as exact numbers in `tests/unit/test_portfolio_scoring.py`.
* `test_score_version.py` compares the page's targets and changelog with the engine's.

## Known limit, not changed here

The engine uses only days on which every holding has a price. One recently listed holding,
however small, shortens the history of the whole account and moves its volatility.
