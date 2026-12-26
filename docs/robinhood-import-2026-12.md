# Reading a complete Robinhood activity export

December 2026. Code: `frontend/src/lib/broker-import/robinhood.ts` (rows to positions and events),
`backend/app/services/ledger_performance.py` (events to gains and return), migration
`0023_ledger_bonus_and_undone_transfers.sql`.

## What each row means

Robinhood publishes no list of its transaction codes. This table comes from a complete real export, checked against an
independent recomputation, and Robinhood's help pages. A code that is not here is left out and named, with its dollars.

| Code | Meaning | Saved as |
|---|---|---|
| Buy, Sell | Trade | `buy`, `sell` |
| BTO, STC, STO, BTC | Option opened or closed. **`BTC` is "buy to close", not Bitcoin** | `option_*` |
| OEXP, OASGN, OEXCS | Option expired, assigned, exercised | `option_*` |
| ACH, RTP, DCF, XENT, ITRF | Bank or card transfer | `deposit`, `withdrawal` |
| ... described as cancelled, reversed or returned | An earlier transfer that never completed | the same kind, sign turned |
| ... described as a withdrawal or transfer fee | Cost of a transfer | `fee` |
| XENT_CC | Card cash back moved in | `deposit` |
| FUTSWP | Money to or from the event contracts account | `deposit`, `withdrawal` |
| CDIV, MDIV, SCAP | Dividend, payment in lieu of one on lent shares, fund gain payout | `dividend` |
| INT, SLIP | Interest and stock lending income, and corrections of them | `interest` |
| MINT | Margin interest | `margin_interest` |
| GDBP, MISC described as a bonus | Paid by the broker for depositing or keeping money | `bonus` |
| GOLD, GMPC, DTAX, AFEE, DFEE | Fees and taxes; GMPC is a credit against GOLD | `fee` |
| REC, GIFT | Free shares | `share_grant` |
| SPL | Split: shares added | `split` |
| SPR, SXCH | Old shares out, new shares in, two rows on one day | `split`, or nothing when one for one |
| CONV, MRGS | Conversion, merger | `unapplied_change` |

An exchange with only one of its two rows on a day is not applied either: half of it says nothing about the result. The
same goes for a row of an unknown type that names a ticker and a quantity. The holding is flagged on the import screen and
left out until the user ticks it, and the saved history gets an `unapplied_change`. That event excludes the holding from
realized gains and withholds the account's return; without it both would be worked out as if nothing had happened.

Within a day, splits come before trades, openings before closings, and expiries last, on both sides.

## Decisions

- **Card cash back is money put in.** Counting it as income would credit investing with card rewards.
- **An undone deposit is a negative deposit.** As a withdrawal it made "you put in" and "you took out" both too large and
  the return on deposits too small.
- **Stock cost stays the diluted cost** (buys minus sells over the shares still held), and the screen says so.
- **An option's premium covers only the contracts still open**, oldest closed first. Maximum loss and break-even are worked
  out from it; the diluted figure mixed in the result of contracts already closed. This is the rule the saved history uses.
- **Gains are stated in one place**, the saved history. The import screen used to show a second figure by another rule.
- **Free shares cost nothing.** Before, a fraction of a free share kept a whole holding out of realized gains.
- **Cash and margin loan are never filled in from the file**, even though its rows add up to a balance. Money spent on
  crypto leaves the account without a row in this export, so for anyone who holds coins that balance is wrong. The screen
  says when the file shows borrowing, because a loan left at zero understates risk.

## Limits

- No crypto, futures or event contract trades: Robinhood reports those separately. Coins are typed in by hand.
- For an account that bought coins, replayed cash will not match the broker's, so no account return is shown. That is
  correct: the file does not contain what it would take.
- A file cannot prove it starts at the opening of the account. The screen asks for the full date range and says how old the
  last row is.

## Release

1. Apply 0023 with the "DB migrate (manual)" workflow. It only widens checks and touches no rows.
2. Deploy backend and frontend together. A new browser against the old database has its import refused as a whole.

A row's kind is part of its identity, so a row that is classed differently is a new row. When this was written, no
transaction history had been saved in production, so this release could not store any row twice. After that:

- **Rolling the application back** leaves holdings and scores alone. For someone who has saved a bonus or an unapplied
  change, "Download as CSV" fails on the old version. Importing the same file again there saves its undone transfers and
  transfer fees a second time, and so does a browser tab left open across the release. Replayed cash is then off by those
  rows, which normally withholds the return. The remedy is to delete that history and import the file once.
- **Restoring the old checks** is possible only while no bonus, undone transfer or unapplied change is saved.
- Roll backend and frontend back together, as they are released.
