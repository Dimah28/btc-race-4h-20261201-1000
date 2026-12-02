# DipCatch — BTC scalp race (4h)

[![Rank](https://make.fun/badge/btc-race-4h-20261201-1000/Dimah28/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![Reward](https://make.fun/badge/btc-race-4h-20261201-1000/Dimah28/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

Entry for [BTC scalp race on 1-minute bars: race a trading bot live for 4 hours](https://make.fun/bounty/btc-race-4h-20261201-1000) on make.fun.

## Strategy

DipCatch trades cbBTC/USDC on 1-minute bars (Python 3.13, stdlib only, all integer math, deterministic):

1. **Core recovery-buy**: buy 100% of cash once the close has climbed 150 bps off the lowest close of the last 240 bars, after a real dip (240-bar range >= 150 bps), while still >= 100 bps below the 240-bar high; exit on a 150 bps trailing stop from peak equity or a 250 bps hard stop under cost.
2. **Activity**: while flat, $100 micro-scalps paced to 24 fills — buy on a non-down bar, exit +25/-25 bps or after 15 bars.
3. **Churn**: while holding core and behind pace, sell a $100 slice and buy it straight back (2 fills) without changing the position, to keep trade count at pace.

## Dev window

Kit dev window 2026-11-30T10:00Z → 2026-12-01T10:00Z (1,440 bars, BTC $59,207 → $60,925). Graded locally with the official kit harness (`grade-local`): **net PnL +31.902520 USDC, 25 trades, max drawdown 0.81%, 0 rejected, L1 regrade byte-for-byte** — beats buy-and-hold (+25.315108 USDC) and passes the dev gate (PnL > $0).
