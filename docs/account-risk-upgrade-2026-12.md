# Account risk upgrade, December 2026

Status: the checks below were run on a local machine before release, on branch
`codex/portfolio-review-1215`, based on `62de581`. The pull request records the
release and what was checked on the live site. No database migration and no
production setting is part of this change.

## 1. What changed for the user

| Before | Now |
| --- | --- |
| A change to a real portfolio was scored on 252 made-up days of returns and labelled "vs your real book" | Both sides come from one capture of the real account: same prices, same days, same cash and loan. A change to cash or to the loan repays exactly what was sold |
| A browser could save any numbers as a plan | A plan is saved only from a signed server result, after the user confirms it. Opening it checks the signature again. Older records stay readable and say "source not verified" |
| A 45% fall and a 5% bad day read as "low" risk, because losses were stored with a plus sign | Every source is converted to "size of the loss" in one place, with its horizon. The score page and the report give the same answer for the same risk |
| Text from a model could show "Your score is 999" | A model may only pick ids of sentences the server wrote. This covers the diagnosis and the six Copilot sections. Opening, revisiting or switching a page never calls a model |
| The day's move used the second-last price bar, even during the session | It is measured between two completed sessions in exchange time. It is called a price move of current holdings, not a profit |
| An option without a price counted as $0 | Unknown is unknown. Whole-account figures disappear, the known part is shown, and the gap says what is missing and where to fix it |
| A crisis "recovery" could restart after a later fall | Recovery is counted from the low inside the episode. "Not recovered by <date>" and "cannot be judged" are separate answers |
| Today waited for every request and led with a score | Net equity, the price move and one plain what-if come first. Each extra block loads, fails and retries on its own |
| The diagnosis could say "Low risk" beside a High alert on the same page | Both read the same limits and the same numbers, and the diagnosis names only the checks it made |
| Opening a company in Research called a paid model by itself. With no figures it still scored 40 to 80 out of 100 | Fixed rules score only the areas that have figures; the others say "No data". A model may only reorder the bull and bear points, on a click |
| A headline score of 50 "Neutral" was shown when nothing had been scored | "Not scored", with the reason and the headlines. The model's own words are never shown |
| Asked what a market fall would do, Copilot said "falls by nan%". It needed a market beta the engine never works out for a signed-in account | It gives the same figure as Today: every stock and fund moves by the stated amount. What has no price is named as left out |
| A backtest gave 0% for days before a holding was listed, filled gaps with old prices, and paid momentum for the jump that made it buy | Only days on which every holding has a price are replayed. The page says when the period starts and why. Under 60 days there is no result. Trades happen at the day's close |
| A stock that fell could be listed under "Top gainers", an unread 13F filing counted as "0 funds hold it", and a failed scan carried today's date | Gainers rose, losers fell, and unknown says unknown. A failed read is tried again within minutes |
| Without the trained model the market page still said what "the next two weeks" would bring | It says the model is not available and describes today's volatility only |
| Return attribution split the gap from the S&P 500 into "allocation" and "selection". The benchmark is one fund without sector weights, so for an account without SPY both always came out as minus the fund's own return | Each holding shows the points it put the mix ahead or behind. They add up to the whole gap |
| Research credited prices and ratios to Yahoo whoever supplied them, because it looked up names nothing writes | Each figure names the provider that supplied it, or none |
| Risk drivers were one page of 15,200 px on a phone, and Research about as long | What stands out comes first. Professional sections open on request, each already naming its main fact. Drivers is now 4,900 px and Research 2,500 px |

## 2. What the figures mean

Money is USD and signed. A missing input gives no figure, never zero.

| Figure | Definition |
| --- | --- |
| Net equity | valued holdings + option value (short legs are negative) + cash − loan. Absent if any holding is unvalued |
| Price move of current holdings | today's quantities × (last completed close − the close before it). Trades, deposits and fees are not in it |
| "If every stock and fund falls 10%" | −10% of each stock, fund and coin; cash and loan fixed. Options are left out, not revalued, so an account that holds one gets no percentage and no check against a limit. Not a market-index move: no beta is involved |
| Share of net equity | loss ÷ net equity before the move. Absent if net equity is zero or negative, the account is not fully valued, or its prices are not all from one recent session |
| What you give up | the same move upwards, for each side |
| Your limit | a dollar amount the user types. Kept for the browser session, per portfolio, move and currency. The app never suggests one, and shows no pass or fail without one |
| One-day bad day (VaR 95) | the 5% quantile of past daily returns of the current mix. About one day in twenty is worse. It is not a maximum loss |
| Comparison result | valid only for its portfolio, holdings, inputs and prices. Changing any of them marks it out of date |
| Review | same method, prices then and now. Splits the change into prices, holdings and money in or out. A change in holdings is not proof that the plan was carried out. If the method version differs, no comparison is shown |

Price series are adjusted for splits only, so a large dividend shows as a
dividend and not as a loss in the total-return history. Adjustment bases are
never mixed inside one series, and no return is measured across a missing
session.

### Model limits, as reported by the current files

* Regime model (`docs/ml/validation_report.md`): probability ranking is the
  useful part. It does not beat "tomorrow looks like today" on class accuracy.
* Factor stress (`docs/risk/stress_backtest_report.md`): the report covers 8
  portfolios over 7 crises. Those are 7 independent events, not 56.
* One-day loss: check it on your own price file. Nothing is downloaded.

  ```sh
  python -m backend.app.risk_validation.one_day_var --prices closes.csv --weights AAA=0.6,BBB=0.4
  ```

  It has been run on synthetic prices only. No accuracy claim follows from that.

## 3. Evidence

### The mixed comparison, measured on both versions

Same demo account, same change: sell $2,000 of AAA and keep the cash.

| | Today's account | Old answer | New answer |
| --- | --- | --- | --- |
| Yearly volatility | 10.3% | 16.3%, shown in red | 8.9% |
| One-day VaR 95 | 1.0% | 1.5% | 0.8% |
| Health Score | 767 | 470 | 734 |

The old answer had the direction of the risk wrong. Its saved plan could only be
reviewed as "Inconclusive". Both versions were measured at the same moment. The
window is one year, so the demo shows slightly different figures on other days: on
December 20 (UTC) the score goes from 752 to 714 and volatility from 10.2% to 8.9%.

### Speed, same machine, data, build type and warm cache

A production build on an M-series Mac with a local database and no network delay, phone
size, 30 loads each. These figures compare two versions. They do not predict
production.

| | Before | After |
| --- | --- | --- |
| First account number on Today, median (p95) | 869 ms (915) | 101 ms (108) |
| The same while every other service is 5 s late | 5.7 s | 0.1 s |
| Page interactive, median | 11 ms | 12 ms |
| API calls: Today / Drivers / Stress / Action Plan | 10 / 14 / 9 / 10 | 11 / 9 / 5 / 7 |
| Third-party calls from the browser | 0 | 0 |
| JavaScript, gzip: Today / Analyze / Research | 503 / 708 / 640 KB | 514 / 696 / 645 KB |
| API process memory after the same load | 326 MB | 299 MB |

"First account number" is the Health Score before and net equity after: the first
figure about the account that each version shows. Much of the gain is one server
fix. Every database client read the CA certificates twice, and seven requests at
once slowed each other from 25 ms to 850 ms. The certificates are now read once.
Clients and user tokens are still separate for each request, and a test sends 24
users at once to prove it.

From Today to a compared result takes 6 actions: open, sell, holding, amount,
where the money goes, run.

### Checks

Run on commit `c6d192d`. Only this document changed after it. The server-side checks
ran one commit earlier; that last commit changed only the attribution panel and its test.

| Check | Result |
| --- | --- |
| Backend (`scripts/ci_checks.sh`, real PostgreSQL) | 3,024 passed, 16 skipped, coverage 86.85% (gate 85%) |
| Risk engine (`tests/`, without `tests/performance`) | 885 passed, coverage 71.56% (gate 60%) |
| Frontend units, types, lint | 1,129 passed, clean |
| Local Supabase: sign-in, row-level security, two servers | 15 passed |
| Playwright, phone and desktop | 223 passed, 1 skipped |
| Copilot grounding, offline | 67 cases, 923 of 923 numbers traced |
| Every linked page of the running demo, as three accounts, an empty account and signed out | 468 page visits, no error, none wider than the screen |
| Formatting, blocking type check | clean |

Skipped, and why:

* 15 backend tests need the local Supabase. They are the 15 in the table, run separately.
* 1 needs the regime model file. It was trained with numpy 2 and this machine has
  numpy 1.26, which cannot read it. **Not run here.** CI uses the pinned versions.
* 1 Playwright test measures finger-size targets. It runs on the phone profile only.

Two faults were found only by running the whole product. Two copies of one
background request, arriving together, could get "queue full" for a job that was
already running. And the attribution split above showed two equal figures on screen,
which no test had questioned. Both are fixed, with tests that fail without the fix.

The `nan` answer was found only on the live site, by asking a real question about a real
price history. Every test had given the score a made-up beta of about 1. The tests now use
the value the engine really returns.

Guards were removed one at a time in separate copies to see the matching test fail:
more than 50 in the comparison code, 47 in Research, 20 in Today, 15 in the market
pages, all 9 findings of the independent review. Six stayed green at first and got new
tests. One in the price history code still does: a later branch gives the same result.

A separate script that counts shares replayed the backtests without using the engine.
The largest difference was 3e-15 over 350 days.

### The worked example, on the real stack

AAA $10,000 · BBB $6,000 · CCC $4,000 · cash $5,000 · no loan. Limit $1,800.

| | Keep current | Sell $2,000 of AAA, keep the cash |
| --- | --- | --- |
| Net equity | $25,000 | $25,000 |
| Cash | $5,000 | $7,000 |
| All stocks −10% | −$2,000 (8.0%), $200 over the limit | −$1,800 (7.2%), exactly at the limit |
| All stocks +10% | +$2,000 | +$1,800 |

With a $3,000 loan, net equity is $22,000 on every side. Keeping the cash gives
$7,000 cash and a $3,000 loan; repaying gives $5,000 and $1,000. The stock loss is
the same, and no extra gain appears. The interest saved is "unknown": the app does
not know the user's rate.

An account with an unpriced protective put and an unpriced stock cannot be
compared. The form names both holdings instead.

## 4. Compatibility and rollback

* **No migration.** New plans use the tables from migrations 0012 and 0015.
* **No new package, key or paid service.** The lowest allowed
  `supabase` version is now 2.29, because the shared certificates need it. Saving uses the
  existing replay and save switches and signing key. With them off, comparing
  works and saving is not offered.
* New optional build variable `NEXT_PUBLIC_DEMO_NOTICE`: a line above every page, set only
  by the local demo. Unset, nothing shows.
* `GET /macro/series` answers 503 instead of 500 when FRED is down. Fund counts, area scores
  and headline scores may be null. `POST /research/verdict` still works, without a model.
* Removed endpoints: `POST /risk/simulate_actions`, with the "expected change" cards,
  its only caller, because they proposed sizes the user had not chosen. And
  `POST /copilot/chat` and `POST /copilot/chat/stream`, which no page called and which
  could return free model text.
* `POST /quant/attribution` has `holdings`, `portfolio_return` and `benchmark_return`
  in place of `brinson`. Every other endpoint kept its fields; some gained new ones.
* Old signed evidence is untouched and opens as before.
* Cached diagnoses and Copilot answers carry a version, so text stored by the old
  check is not reused.
* Deploy the backend before the frontend: the new pages call `/api/v1/account/*`.
  In between, the old Action Plan page shows its general cards, and the old attribution
  and Research pages can show an error. Deploy the frontend straight after.

Rollback: deploy the two previous image tags with `scripts/deploy-ec2.sh`,
frontend first. Plans saved in the meantime stay in `risk_plans`; the old version
lists them as ordinary records.

## 5. Remaining risks

* Id selection was tested with scripted replies only. No paid model was called, so how
  well a real model picks is unknown. A bad pick shows a less relevant true sentence.
* Copilot answers are plainer than before: they are made of fixed sentences.
* Price sources: whether Massive and Yahoo data may be shown to the public at scale is
  **not confirmed**. Nothing here widens that use. File import and the demo work without them.
* The dividend rule for newer yfinance versions is covered by tests with stored
  samples, not by a live download.
* Two public pages that render on every request, `/risk-today` and the model card, can log
  React error 418 when many tabs load at once: 39 of 1,040 visits under that load, and once
  in normal browsing. The old version does the same (14 of 400). React draws the page again
  and nothing is missing. Not fixed: it comes from how the framework sends a page in pieces.
* Peer ratios such as P/E come from FMP only. Without it the peer table shows sizes, growth
  and margins, and a dash for the rest.
* Not tested: Safari, a real phone, a screen reader used by a person, real market
  data, production load.

## 6. Measuring use, without private data

Events already sent carry only stage names and outcomes. They never carry tickers,
amounts, file contents, prompts or email addresses.

| Question | Event |
| --- | --- |
| First trusted result | `first_score_completed`, or `stress_test_completed {outcome: comparable}` |
| Comparison | `stress_test_started`, then `stress_test_completed` with `comparable`, `not_comparable`, `incomplete` (data missing) or `failed` |
| Saved | `risk_plan_saved` |
| Reviewed | `risk_plan_reviewed {outcome: comparable, version_changed, account_incomplete}` |

* **Valid comparison rate, first week** = accounts with at least one
  `comparable` result within 7 days of their first portfolio ÷ accounts that
  created a first portfolio and are at least 7 days past it.
* **Due review rate** = plans reviewed with outcome `comparable` from 1 day before to 7 days after
  their review date ÷ plans whose review date is at least 7 days in the past and
  which were not deleted. The denominator comes from the saved plans themselves.

No value is given here: there is no data yet.

## 7. Usability test script, 5 people

Not carried out yet. 20 minutes each, on the person's own phone size, using the demo
account. Do not explain the app. Ask people to think aloud.

1. Open Today. "In ten seconds: how much is in this account, and as of when?"
2. "What could hurt this account most? How do you know?"
3. "You do not want to lose more than $1,800 in a 10% fall. Does this account fit that?"
4. "Try selling $2,000 of AAA and keeping the cash. What gets better? What do you give up?"
5. "Did you just sell anything? How can you tell?"
6. "Save this so you can look at it next month. Now find it again."
7. Open "Account with gaps". "Why is there no total? What would you do next?"

| Pass if the person, unaided | Target |
| --- | --- |
| says the net equity and the price date in 10 seconds | 4 of 5 |
| says the loss is $200 over their limit | 4 of 5 |
| names the cost: $200 less in a 10% rise | 4 of 5 |
| says that nothing was traded | 5 of 5 |
| finds the saved plan again | 4 of 5 |
| names the missing prices as the reason for no total | 4 of 5 |

Write down the words people use for "net equity" and "what-if". Any confusion about
whether a trade happened blocks release.

## 8. Run it

```sh
cd frontend && npm ci && cd ..
/opt/anaconda3/bin/python scripts/run_local_demo.py          # http://127.0.0.1:3210
/opt/anaconda3/bin/python scripts/run_local_demo.py --stop
```

Made-up accounts and prices, a real local database with real sign-in, the real API
and the real frontend, no internet. The script prints the sign-in details.
