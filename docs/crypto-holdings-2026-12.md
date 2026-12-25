# Crypto holdings, December 2026

Status: checked on a local machine on branch `codex/crypto-holdings`, based on
`3dddf09`. The pull request records the release and the live checks. No
database migration, no new setting and no paid data source is part of this
change.

## 1. What changed for the user

| Before | Now |
| --- | --- |
| The holdings form offered stocks and options only. A coin saved by an import or an older form showed as "unsupported" and was left out of every figure | "+ add crypto" offers 14 coins by name. Quantities keep up to 8 decimals; average cost is optional |
| `BTC` typed as a ticker meant the US-listed security of that name | A coin is always held under its dollar pair (`BTC-USD`). `BTC`, `ETH` and `SOL` stay what they are: US-listed tickers |
| A broker line for `BTC-USD` became a stock row | It becomes a crypto row |
| Coin prices had no rule for weekends or for when a day is over | See section 2 |
| What-if text said "every stock and fund" | It says "every stock, fund and coin" when a coin is held, and only then |
| Copilot did not know "比特币" or "bitcoin" meant the held pair | Names in English and Chinese find the held pair; the answer starts with its share, value and rank, named "Bitcoin (BTC)" |
| A coin pair in Research looked up a company | Research fetches nothing for a pair, says it covers companies and funds, and links to Holdings |

Supported: BTC, ETH, SOL, XRP, ADA, DOGE, LTC, AVAX, LINK, BCH, XLM, DOT, SHIB,
ETC. Each returned daily yfinance bars, weekend days included, on 2026-12-20.
Any other pair is refused when it is entered and named as unsupported if it is
already saved. It is never valued at zero.

## 2. How a coin is valued and measured

| Topic | Rule |
| --- | --- |
| Price source | yfinance only. Massive serves US stocks and is never asked for a coin |
| When a day's price is final | A coin's daily bar covers one UTC day, so it is final at the next UTC midnight, not at the US close |
| Valuation day | Coins are valued on the same session date as the stocks. A weekend or holiday bar, and a quote taken on one, is never a valuation day |
| During a weekday | The coin's latest trade is used, as for a stock during the session. Between the US close and UTC midnight, a coin without a current trade can move the whole account to the previous session, so every holding is compared on the same day |
| Weekend moves | They are not lost: they appear in the next session's change |
| Past risk | Returns are taken session to session, so a coin's Friday-to-Monday move is one return, as for a stock |
| Crisis replay | A coin is not covered before it traded. That is shown as a gap, never as a 0% move |
| Company discovery (13F, sentiment, news) | Coins are left out: those sources are about companies |
| Largest-holding share | Of everything held, coins included. The label says so when a coin is held |

Today shows the rule in one sentence under the figures.

## 3. What changes for saved data

- Holdings are stored in the existing JSONB field: key `BTC-USD`, `asset_type`
  `"crypto"`. A listed pair always reads back as a coin, whatever type an older
  writer saved.
- The signed comparison receipt now hashes `crypto_assets` and
  `market_calendar`, because both change how a comparison is computed. A
  receipt made before this release fails "verify" as a change of method. The
  shared holding rules (`services/_common.py`) are pinned too, because they
  decide which holdings are options and coins. Saved plans and their evidence
  stay readable.

## 4. Also changed, for every account

- **Copilot no longer prices an option contract as a share.** Its score used
  to fetch every holding key, so an option's per-share premium could enter the
  book without the 100-share multiplier. It now prices what the score page
  prices: no options, no unsupported coins. Copilot scores for books with
  options can therefore move.
- **History (backtest, attribution, VaR check)** fetches the same set. An
  unsupported coin is named in the notes ("BNB-USD is left out: this coin is
  not supported yet.") instead of being priced as a stock. A book with nothing
  to replay is a 422 `no_priced_holdings` before any fetch.
- **Copilot exposure rank** counts holdings, not the cash it folds in as a
  position: "#2 of 6 holdings", not "of 7".
- **A typed "BTC"** means the user's coin when they hold `BTC-USD` and not the
  fund; Copilot then answers from the holding and does not research the fund.
  A held fund named BTC is researched as before.
- **The direct answer to a question about one holding** starts with its share,
  value and rank instead of the health score.
- **Largest-holding wording** says "of your invested money", the same base as
  the Today insight; it no longer says "of your stocks and funds".
- **Fix texts for an unvalued coin** match the cause: an unlisted coin lists
  the supported ones; a listed coin in another currency asks for USD; a coin
  saved under its bare symbol ("BTC" with type crypto) points at its pair.

## 5. Checks

- Backend 3006 passed, 110 skipped (94 need a local Postgres, 15 a local
  Supabase, 1 the trained model file). Engine suite 896 passed. Frontend
  vitest 1214 passed; `tsc` and lint clean. Browser suite (mocked APIs,
  desktop and phone profile) 223 passed, 1 skipped (a touch-only check on
  desktop). Copilot grounding eval: 67 cases, 923 claims, 100% traceable.
- Every new assertion was broken on purpose and went red, then restored.
- An independent read-only review found one medium and several low issues;
  all are fixed above (section 4) with tests.
- Local demo (`scripts/run_local_demo.py`, made-up prices) on a 375 px phone:
  an account of three stocks plus 0.12345678 BTC, 1.5 ETH without a cost and
  20 SOL. Net equity, the day's move and the 10% what-if were recomputed by
  hand and matched to the cent. Selling $2,000 of Bitcoin into cash lowered the
  10% loss by exactly $200 and left net equity unchanged. Asked "我的比特币占组合多少？",
  Copilot answered 20.8%, $7,942, from the holding.

## 6. Rollback

Revert the pull request and deploy the previous image. Coin rows saved in the
meantime then show as "unsupported" and are left out, with the gap named; no
figure becomes silently wrong and no data is deleted.

## 7. Known limits

- Data rights for yfinance coin prices have not been reviewed. They are the
  same source and the same terms already used for stocks.
- Only the 14 listed coins. Stablecoins, staking rewards, wallet transfers and
  crypto futures are not read.
- A coin's latest trade and a stock's last close can be hours apart on the same
  date. The page names the price time.
- Tested in Chromium (desktop and phone profile). Safari's engine was not run.
