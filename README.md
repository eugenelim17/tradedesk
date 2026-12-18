# TradeDesk

TradeDesk is a paper-trading lab that records what a strategy knew at the close, simulates the next trading session, and keeps experimental rules separate from the active paper account.

**[Open the interactive demo](https://eugenelim17.github.io/tradedesk/)** · [Download the source](https://github.com/eugenelim17/tradedesk/archive/refs/heads/main.zip)

For an offline copy, open `docs/index.html` in a browser. The bundled demo uses fictional companies, deterministic prices and a $10,000 simulated account. All interactions run locally.

## A 90-second walkthrough

1. In **Morning brief**, choose **Compare two fills**. Both paths see a $100 closing price. The portfolio reserves nine shares with a $103 all-in ceiling. Reveal the opening auction. A $2 change at entry reverses the sign of the trade even though every closing price matches. Compare the fingerprints and the result of replaying a delivery after a simulated crash.
2. Choose **Replay an entry day** and search for **NVLE**. Step to the next session. The signal changes from Buy to Hold only after the opening fill. Select October 27 and October 28 to see a scheduled exit and its execution.
3. Open **Portfolio** and **Activity** to reconcile the sale, costs and cash. In **Research**, compare five rules under normal and doubled transaction costs. The parallel account can never promote itself to the active strategy.

## Reproduce the run

Use Python 3.13 in the extracted directory. The initial install needs access to the two pinned packages or a local package cache. All remaining steps work offline.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B -m tradedesk batch --demo
.venv/bin/python -B -m tradedesk audit --demo
.venv/bin/python -B -m replay.verify_demo
.venv/bin/python -B -m unittest discover -s tests
```

The demo covers 55 closes, 15 buy reservations, 25 fills including exits and $22.10414 in costs. The final simulated account value is $10,110.85. Running the same batch again should leave the audit digest unchanged. The independent execution check covers 20 fixtures. The browser suite in [tests/browser.cjs](tests/browser.cjs) is optional and requires Node, Playwright and Chromium.

## Code tour

| Question | Where to look |
| --- | --- |
| Can a later listing affect a past decision? | [Dated stock universe](tradedesk/feeds.py) and [market inputs](tradedesk/market.py) |
| How does sizing avoid a future price? | [Reservation, execution and settlement](replay/swing.py) |
| What happens after a duplicate delivery? | [Ledger](tradedesk/book.py), [SQLite transactions](tradedesk/store.py) and [recovery example](replay/verify_demo.py) |
| What happens when prices arrive late? | [Publication cutoff](tradedesk/batch.py), [expired views](tradedesk/web/core.js) and [regression tests](tests/test_integrity.py) |
| Can an experiment write into the paper account? | [Registered trials](tradedesk/research.py) and [separate forward comparison](tradedesk/comparison.py) |
| Can balances be recomputed without the strategy code? | [Read-only Decimal audit](tradedesk/audit.py) and [error injection tests](tests/test_audit.py) |

## Design choices and limits

A constrained monthly strategy keeps execution rules easy to inspect. Daily research screens can surface stocks without placing orders. The paper account uses a 5% closing exit trigger and an 8% drawdown pause. A gap at the next open can exceed those thresholds. The simulated data demonstrates software behavior and supplies no evidence of real profitability.

SQLite supports a single writer. The report files are replaceable views. A failure to write the first report rolls back the pending decision. The audit checks the saved account against cash flows and the JSON report. Independent files and SQLite cannot share one crash-atomic filesystem transaction. After an interrupted run, rerun the batch and compare the audit output.

This package contains source, tests and a generated fictional demo. It excludes private inputs, private experiments, account ledgers, credentials and deployment configuration. No broker integration exists. The private historical evaluator requires a separately obtained frozen data set.
